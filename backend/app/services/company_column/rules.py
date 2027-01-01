"""The rules that locate company values in a workbook, whatever its layout (``docs/company-column.md`` section 2).

No layout is assumed. A calculation line is found where a facility and a fuel are named together:

* **a row**: one cell names the facility (its Setup id, name, or a word of the name no other facility has) and one
  starts with the fuel; the values are the row's other cells, each named by its column header;
* **a column**: a header row names facilities (a blank cell takes the merged cell on its left) and a row just below
  names the fuels; the values are the column's cells, each named by its row label, unit column and the section
  heading above it ("Emissions, 100%" / "CO2" / "t").

* **a titled table**: the title above a table (or the sheet's name) names the facility and the fuel, and its rows are
  records and a "Total" row: a tab per fuel or per site.

A table, section or row about vehicles is never read for these lines, and one that may be is not either for a fuel vehicles
burn (``about``). A table read in part gives no total.

A table with a period (Quarter, Month, a month-named sheet) or with several rows for one line holds **records**; a
table with one row per line holds the line's **totals**. Factors are traced to the factor table they were copied from
(same fuel, same number, the other gases' factors on the same row); GWPs to the rows under a GWP heading (CO2 must be
1); category and Scope 1 totals to rows that name them. Two cells that both fit with different numbers are never
added or chosen between: the value is left out and listed as ambiguous. Pure: no I/O, nothing guessed.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache

from backend.app.domain import fuel_units
from backend.app.services.company_column import about, periods
from backend.app.services.company_column.about import norm
from backend.app.services.company_column.grid import (
    Cell, Grid, number_of, parse_a1, says_higher_basis, says_lower_basis,
)
from backend.app.services.company_column.values import GASES, Found, LineLocated, Located, adds_up

ORIGIN = "rules"
MAX_LABEL_CHARS = 60  # a facility or fuel cell is a short label, never a note
_STOP = frozenset({"the", "of", "and", "office", "offices", "site", "building", "facility", "inc", "llc", "ltd", "co",
                   "corp", "company", "jv", "hq"})
FUELS: tuple[tuple[str, tuple[str, ...]], ...] = (  # family, aliases a fuel cell starts with (longest first per family)
    ("natural_gas", ("natural gas", "nat. gas", "nat gas", "natgas", "ng")),
    ("diesel", ("distillate fuel oil", "distillate", "diesel", "dfo", "gas oil", "no. 2 fuel oil", "#2 fuel oil",
                "fuel oil no. 2", "heating oil")),
    ("residual_oil", ("residual fuel oil", "no. 6 fuel oil", "#6 fuel oil", "bunker")),
    ("propane", ("propane", "liquefied petroleum gas", "lpg", "lp gas")),
    ("kerosene", ("kerosene",)),
    ("gasoline", ("motor gasoline", "gasoline", "petrol")),
    ("coal", ("coal", "anthracite", "bituminous", "sub-bituminous", "lignite")),
    ("wood", ("wood", "biomass")),
)
_MONTH = re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b|^q[1-4]\b", re.I)
_PERIOD_HEADER = re.compile(r"\b(quarter|month|period|date|billing)\b")
_NOT_A_VALUE = frozenset({"n/a", "na", "-", "--", "not applicable", "not reported", "none", "nil"})
_GAS_TOKEN = {"co2": "CO2", "ch4": "CH4", "n2o": "N2O"}
_GAS_NAME = {"co2": "CO2", "carbon dioxide": "CO2", "ch4": "CH4", "methane": "CH4", "n2o": "N2O",
             "nitrous oxide": "N2O"}
_SOURCE_NAMES = re.compile(r"emission factors? hub|ghg emission factors|40 cfr|subpart c|climate registry|defra|"
                           r"ipcc 2006", re.I)
# Added to the reason of an ``ef_source`` found by the shortest-text fallback, away from the factor rows: a stray note.
EF_SOURCE_FAR = " (not next to the factor rows)"
_CATEGORY = re.compile(r"^(?:total )?stationary(?: combustion)?(?: emissions)?(?: total)?$")
_SCOPE1 = re.compile(r"^(?:total )?scope 1(?: total| emissions)?$")
_GWP_HEADING = re.compile(r"\bgwps?\b|global warming potential")

_TOTAL_ROW = re.compile(r"\btotals?\b|^(?:annual|full year|year|sum|overall|all\b.*)$")
_VEHICLE_FUELS = frozenset({"diesel", "gasoline", "propane"})  # burned in vehicles too: a table has to leave no doubt
# columns that say who sold it, where it is or what somebody noted: never what the row is about
_ASIDE = re.compile(r"\b(?:suppliers?|vendors?|providers?|utility|company|notes?|comments?|remarks?|deliver\w*|carriers?|address|"
                    r"locations?|city|state|accounts?|invoices?|bills?|tickets?|ref|references?|meters?|facility|facilities|"
                    r"sites?|plants?|buildings?|offices?|files?|documents?|data source|paid by|contacts?|entity|region)\b")
# a column naming somebody else: a supplier "Fleet Fuels" is neither the "Fleet Street" site nor a fuel
_PARTY = re.compile(r"\b(?:suppliers?|vendors?|providers?|carriers?|notes?|comments?|remarks?|contacts?|paid by)\b")
_NOTE_HEAD = re.compile(r"\b(?:notes?|comments?|remarks?)\b")
_CATEGORY_HEAD = re.compile(r"\b(?:category|categories|types?|assets?|equipment|use|uses|source|sources|activity|class|"
                            r"scope|sector|unit id|description)\b")
_NOT_USED = re.compile(r"\b(?:contract\w*|demand|capacity|max|maximum|min|minimum|limit|allot\w*|allowance|nominat\w*|"
                       r"commit\w*)\b")
_NOT_A_RECORD = re.compile(r"\bsub ?-?totals?\b|^(?:averages?|avg|mean|yoy|ytd)\b|"
                           r"^(?:change|variance|difference)(?:$|:| (?:vs|from|in|since|to|%)\b)|"
                           r"^(?:prior|previous|last) (?:year|period|month)\b|^(?:budget|forecast|planned|target|baseline)$")
_TOTAL_ONLY = re.compile(r"^(?:(?:grand|annual|overall|year|site) )?totals?:?$|^(?:annual|sum|all(?: (?:meters|accounts|sites|suppliers|periods|months))?)$")
_SUBTOTAL = re.compile(r"\bsub ?-?totals?\b")
_FIGURE_KINDS = frozenset({"activity", "annual", "month", "converted", "mass", "mass_share", "co2e", "sum_co2e", "total", "co2e_total",
                           "co2e_plain"})
_YEAR_ONLY = re.compile(r"^(?:fy|cy|year|fiscal year|calendar year)? ?(20\d{2})(?:\.0)?$")
_YEAR_HEAD = re.compile(r"^(?:reporting |fiscal |calendar )?year$")
_CONVERSION = re.compile(r"^(.{1,30}?) (?:to|into|->) (.{1,30})$")


# --- text -------------------------------------------------------------------------------------------------------
def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", norm(text))


@lru_cache(maxsize=20000)
def fuel_family(text: str) -> str | None:
    """The fuel a short label starts with ("Nat gas - heating" -> natural_gas); None for anything else."""

    clean = norm(text)
    if not clean or len(clean) > MAX_LABEL_CHARS:
        return None
    for family, aliases in FUELS:
        for alias in aliases:
            if clean.startswith(alias) and (len(clean) == len(alias) or not clean[len(alias)].isalnum()):
                return family
    return None


def _fuel_in(text: str) -> str | None:
    """The one fuel a title names, wherever in it ("Boiler natural gas, North Plant"); None for several."""

    clean = norm(text)
    found = {family for family, aliases in FUELS for alias in aliases
             if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", clean)}
    return next(iter(found)) if len(found) == 1 else None


def line_family(fuel: str) -> str | None:
    """A line's fuel (its level 2 label or key) as a family."""

    return fuel_family(fuel.replace("-", " ").replace("_", " "))


@dataclass(frozen=True)
class LineRef:
    """A calculation line as the locator sees it: its key, its facility and its fuel. Never a recomputed number."""

    key: str
    facility: str  # the facility's Setup id (or its name when it has none)
    names: tuple[str, ...]  # what the facility is called: id, name, codes
    fuel: str  # the line's fuel, as its level 2 label
    unit: str | None = None  # the line's activity unit, canonical

    @property
    def family(self) -> str | None:
        return line_family(self.fuel)


class Facilities:
    """Which facility a short cell names: an id or name exactly, an id as a whole word, or words of a name that no
    other facility's name has ("Irving HQ" is "Irving Headquarters" when no other site is in Irving)."""

    def __init__(self, lines: Sequence[LineRef]) -> None:
        names: dict[str, set[str]] = defaultdict(set)
        for line in lines:
            names[line.facility].update(n for n in line.names if n and n.strip())
        self.exact: dict[str, set[str]] = defaultdict(set)
        self.ids: dict[str, set[str]] = defaultdict(set)
        words: dict[str, set[str]] = {}
        for facility, given in names.items():
            for name in given:
                self.exact[norm(name)].add(facility)
                if re.search(r"[a-z]", norm(name)) and len(norm(name)) >= 2 and " " not in norm(name):
                    self.ids[norm(name)].add(facility)
            words[facility] = {t for n in given for t in tokens(n) if len(t) >= 3 and t not in _STOP
                               and not t.isdigit()}
        self._matched: dict[str, str | None] = {}
        self.distinct = {f: {t for t in ws if not any(t in other for g, other in words.items() if g != f)}
                         for f, ws in words.items()}

    def match(self, text: str) -> str | None:
        if text not in self._matched:
            self._matched[text] = self._match(text)
        return self._matched[text]

    def _match(self, text: str) -> str | None:
        clean = norm(text)
        if not clean or len(clean) > MAX_LABEL_CHARS:
            return None
        exact = self.exact.get(clean, set())
        if len(exact) == 1:
            return next(iter(exact))
        if exact:
            return None
        found: set[str] = set()
        for ident, facilities in self.ids.items():
            if re.search(rf"(?<![a-z0-9-]){re.escape(ident)}(?![a-z0-9-])", clean):
                found |= facilities
        if len(found) == 1:
            return next(iter(found))
        if found:
            return None
        seen = set(tokens(clean))
        scores = {f: len(ws & seen) for f, ws in self.distinct.items() if ws & seen}
        if not scores:
            return None
        best = max(scores.values())
        top = [f for f, s in scores.items() if s == best]
        return top[0] if len(top) == 1 else None


# --- what a header or label says a value is -----------------------------------------------------------------------
@dataclass(frozen=True)
class Kind:
    name: str  # activity, unit, converted, heat, carbon, ef, mass, mass_share, co2e, sum_co2e, total, co2e_total,
    #            co2e_plain, share, scope, ef_source, basis, period, month, annual
    gas: str | None = None
    numerator: str | None = None  # a factor's mass unit (kg, g, lb)
    per: str | None = None  # a rate's denominator as printed ("mmbtu", "unit", "gal")
    unit: str | None = None  # an output's mass unit as the header prints it (t, kg, g, lb, kt); None: not printed
    energy: str | None = None  # a heat content's unit of energy as the header prints it (MMBtu, Btu, ...); None: not printed
    lower: bool = False  # on a lower (net) heating value: never a higher one, nor a factor to use with one
    higher: bool = False  # a heat content whose own header or row says HHV: nothing elsewhere takes that away
    role: str | None = None  # a period column's: "start", "end", "month"
    measure: str | None = None  # the activity unit its own header prints ("Gallons", "Quantity (gal)"), canonical


# Units of energy a heat content's header prints. "MBtu" is a thousand Btu or a million: shown as printed, never converted.
_ENERGY_WORD = re.compile(r"(?<![a-z0-9])(mmbtus?|mm btus?|million btus?|kbtus?|thousand btus?|mbtus?|btus?|therms?|"
                          r"dekatherms?|dth|gj|mj|mwh|kwh)(?![a-z0-9])")
_ENERGY_NAME = {"mmbtu": "MMBtu", "mm btu": "MMBtu", "million btu": "MMBtu", "kbtu": "kBtu", "thousand btu": "kBtu",
                "mbtu": "MBtu", "btu": "Btu", "therm": "therm", "dekatherm": "Dth", "dth": "Dth", "gj": "GJ", "mj": "MJ",
                "mwh": "MWh", "kwh": "kWh"}
# "low", "lower", "inferior" or "net" beside heat, heating or calorific, on either side; not "net heating oil" (a fuel),
# "heating oil, low sulfur" or "heat content, net usage", and not an LCV that is a light commercial vehicle
_LOW = r"(?:low|lower|inferior|net)"
_LOWER_TERM = (
    r"\b(?:lhv|ncv|net cv|lcv(?![\s-]*(?:fleet|vans?|vehicles?|trucks?)))\b"
    rf"|\b{_LOW}[\s)-]+(?:heat|heating|calorific)\b(?![\s-]*(?:fuel )?oil)"
    rf"|\b(?:heat|heating|calorific)(?:[\s-]+(?:content|value)s?)?(?:\s*\([^()]*\))?[\s,;:|(\[-]+{_LOW}\b"
    r"(?![\s-]*(?:sul(?:f|ph)ur|usage|use|consum|quantity|volume|gallons?|therms?|amount))")
_LOWER = re.compile(_LOWER_TERM)
_PER = re.compile(r"(?:\bper\s+|/\s*)((?:short|metric|long) tons?|(?:standard )?cubic (?:feet|foot|meters?|metres?)|cu\.? ft|"
                  r"us gal(?:lons?)?|\d[\d,.^]*|[a-z][a-z0-9]*)")


def _says_higher(text: str) -> bool:
    """A header of the column says a higher heating value. ``text``: the headers above a cell, "|" between them; the
    one nearest the figures, when it says lower, is not outvoted."""

    parts = [p.strip() for p in norm(text).split("|")]
    return not _says_lower(parts[-1]) and any(says_higher_basis(p) and not _says_lower(p) for p in parts)


def _says_lower(text: str) -> bool:
    """A header or row says of its own heat content that it is a lower (net) one."""

    return is_lower_heating(text) or says_lower_basis(text)


def is_lower_heating(text: str | None) -> bool:
    """The text says a lower (net) heating value ("LHV", "net calorific value")."""

    return bool(text) and _LOWER.search(norm(str(text))) is not None


def _energy(text: str) -> str | None:
    """The one unit of energy a heat content's header prints; None when it prints none, or several."""

    named = [(m.group(1).removesuffix("s"), text[:m.start()]) for m in _ENERGY_WORD.finditer(text)]
    if any(re.search(r"\d\s*$", before) for _, before in named):  # "1,000 Btu": a multiple this does not read
        return None
    found = {_ENERGY_NAME[name] for name, before in named if not re.search(r"(?:per|/)\s*$", before)}
    return next(iter(found)) if len(found) == 1 else None


def _heat_per(text: str, energy: str | None) -> str | None:
    """What a heat content is per, as printed: the first unit named after "per" or "/", else the word there."""

    named = [m.group(1) for m in _PER.finditer(text)]
    return next((p for p in named if _canonical(p) is not None), named[0] if named else "unit" if energy else None)


def _period_role(text: str) -> str | None:
    words = set(tokens(text))
    if "date" in words and words & {"invoice", "bill", "billing", "due", "paid", "payment", "received", "entered"}:
        return "issued"  # when the bill was made or paid, not the period it is for
    if words & {"start", "starts", "begin", "beginning", "from"}:
        return "start"
    if words & {"end", "ends", "ending", "to", "through"}:
        return "end"
    return "month" if "month" in words else None


_CO2E = re.compile(r"(?<![a-z0-9])(?:(?:t|mt|kt|kg|g|lbs?)\s?)?co2\s?-?\s?(?:e|eq|equivalents?)(?![a-z0-9])")
_MASS_WORDS = {"t": "t", "mt": "t", "tonne": "t", "tonnes": "t", "kt": "kt", "kg": "kg", "g": "g", "lb": "lb",
               "lbs": "lb"}
_MONEY = frozenset({"usd", "cost", "costs", "spend", "price", "eur", "gbp", "dollars", "cad", "aud"})
_ANNUAL = frozenset({"annual", "total", "year", "yearly", "ytd", "fy"})
_MONTH_HEADER = re.compile(r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*|q[1-4])"
                           r"(?:[ -]?'?(?:\d{2}|\d{4}))?$")
_ACTIVITY_DIMENSIONS = (fuel_units.LIQUID_VOLUME, fuel_units.GAS_VOLUME, fuel_units.ENERGY, fuel_units.FUEL_EQUIVALENT)


def output_unit(context: str) -> str | None:
    """The one mass unit a header prints for an output ("CO2 (kg)", "Total (tCO2e)", "Emissions (metric tons)"); None
    when it prints none, an ambiguous one ("tons": short or metric?) or several. Never assumed."""

    text = norm(context)
    found: set[str] = set()
    if re.search(r"\bmetric\s+ton", text):
        found.add("t")
        text = re.sub(r"\bmetric\s+tons?\b|\bmetric\s+tonnes?\b", " ", text)
    if re.search(r"\btons?\b", text):
        return None  # short or metric: not said
    for word in tokens(text):
        base = re.sub(r"co2(?:e|eq)?$", "", word) if word not in ("co2", "co2e", "co2eq") else ""
        unit = _MASS_WORDS.get(base)
        if unit:
            found.add(unit)
    return next(iter(found)) if len(found) == 1 else None


def _gas_of(words: list[str]) -> str | None:
    gases = {_GAS_TOKEN[w] for w in words if w in _GAS_TOKEN}
    return next(iter(gases)) if len(gases) == 1 else None


@lru_cache(maxsize=20000)
def classify(context: str) -> Kind | None:
    """What a column header or row label (with its section and unit column) names. None: not a company value."""

    text = norm(context)
    words = tokens(context)
    if not words:
        return None
    co2e = _CO2E.search(text) is not None
    gas = _gas_of(tokens(_CO2E.sub(" ", text)))  # "CO2 equivalent (t)" names no single gas
    if _MONEY & set(words) or "$" in text:
        return None
    share = any(w in ("equity", "ownership", "owned", "consolidated", "consolidation") for w in words) or \
        re.search(r"\bshare\b", text) is not None
    per = re.search(r"\bper\s+([a-z0-9]+)|/\s*([a-z][a-z0-9]*)", text)
    per_unit = (per.group(1) or per.group(2)) if per else None
    if words in (["scope"], ["scope", "1"]) or text == "scope":
        return Kind("scope")
    if words in (["unit"], ["units"], ["uom"]) or text in ("unit of measure", "units of measure"):
        return Kind("unit")
    if "basis" in words and not gas and ("factor" in words or "unit" in words):
        return Kind("basis")
    if "source" in words:
        return Kind("ef_source") if ("emission" in words or "ef" in words or "factor" in words) and \
            "heat" not in words else None
    if _PERIOD_HEADER.search(text) and not gas:
        return Kind("period", role=_period_role(text))
    if _MONTH_HEADER.match(text):
        return Kind("month")
    if set(words) <= _ANNUAL:
        return Kind("annual")
    if "gwp" in words or "warming" in words:
        return None  # engagement-wide (``_gwps``)
    if "carbon content" in text:
        return Kind("carbon", per=per_unit)
    factor = "factor" in words or "factors" in words or "ef" in words or re.search(r"\b(kg|g|lb)\s*(per|/)", text)
    if gas and not co2e and set(words) & {"unit", "units"} and \
            set(words) <= {"co2", "ch4", "n2o", "emission", "factor", "factors", "ef", "unit", "units"}:
        return Kind("ef_unit", gas)  # "CO2 unit": what the factor beside it is in
    if factor and gas and not co2e:
        numerator = next((w for w in words if w in ("kg", "g", "lb", "lbs")), None)
        return Kind("ef", gas, numerator=numerator, per=per_unit, lower=is_lower_heating(text) or "net" in words)
    if "heat content" in text or "hhv" in words or "heating value" in text or "conversion" in words or \
            "calorific" in text or "lhv" in words or "ncv" in words or "gcv" in words or \
            ("lcv" in words and (len(words) == 1 or _ENERGY_WORD.search(text) is not None)) or \
            re.search(r"\b(mm)?btu per\b", text):
        energy = _energy(text)
        higher = _says_higher(context)
        return Kind("heat", per=_heat_per(text, energy), energy=energy,
                    lower=not higher and (_says_lower(text) or "net" in words), higher=higher)
    unit = output_unit(text)
    if co2e:
        if share:
            return None if gas else Kind("total", unit=unit)
        if gas:
            return Kind("co2e", gas, unit=unit)
        if "reported" in words:
            return Kind("total", unit=unit)
        if "100%" in text.replace(" ", "") or "gross" in words:
            return Kind("sum_co2e", unit=unit)
        return Kind("co2e_total" if "total" in words else "co2e_plain", unit=unit)
    if gas:
        return Kind("mass_share" if share else "mass", gas, unit=unit)
    if share:
        return Kind("share")
    if "energy" in words or text in ("mmbtu", "(mmbtu)"):
        return Kind("converted", lower=is_lower_heating(text))
    if _SHARE_NAME.search(text):
        return Kind("share")
    if any(w in ("quantity", "qty", "consumption", "usage", "used", "volume", "activity", "delivered",
                 "purchased") for w in words):
        return Kind("activity", measure=_measure(text))
    named = _measure(text)
    if named is not None and (fuel_units.canonical_unit(text) or set(words) & {"billed", "burned", "consumed"}):
        return Kind("activity", measure=named)  # "Gallons", "Therms billed"
    return None


def _measure(text: str) -> str | None:
    unit = _canonical(text)
    return unit if unit is not None and fuel_units.dimension_of(unit) in _ACTIVITY_DIMENSIONS else None


# --- what the rules collect for a line before deciding ------------------------------------------------------------
@dataclass
class _Copy:
    cell: Cell
    kind: Kind
    unit: str | None = None  # the activity unit on the same row or column, canonical
    period: tuple[str, str | None] | None = None  # the month column (or sheet) an activity record is in: (text, role)
    table: tuple[str, int, str] | None = None  # the totals table it is in


@dataclass
class _Collected:
    identity: list[tuple[str, Cell]] | None = None
    records_identity: list[tuple[str, Cell]] | None = None
    totals: dict[str, list[_Copy]] = field(default_factory=lambda: defaultdict(list))
    records: list[list[_Copy]] = field(default_factory=list)  # one list per record row
    records_source: tuple[str, ...] | None = None
    unit_text: str | None = None
    titled: set[tuple[str, int]] = field(default_factory=set)  # the titled tables its records are in
    tables: set[tuple[str, int, str]] = field(default_factory=set)  # the totals tables the line is in
    recorded: dict[tuple[str, int, str], list[_Copy]] = field(default_factory=lambda: defaultdict(list))  # table -> records


def _canonical(text: str | None) -> str | None:
    if not text:
        return None
    return fuel_units.canonical_unit(text) or fuel_units.find_unit(text)


def _header_above(grid: Grid, sheet: str, row: int, column: int, depth: int = 12) -> str:
    """The header of a cell in a table: the first text above it in its column (skipping numbers and "n/a"), with the
    text above that when it too is text; a blank header cell takes the merged cell on its left."""

    found: list[str] = []
    for r in range(row - 1, max(0, row - depth), -1):
        cell = grid.get(sheet, r, column)
        if cell is None:
            if found:
                # a merged header over several columns: the text on the left in the same row
                left = next((c for c in reversed(grid.row(sheet, r)) if c.column < column and c.number is None), None)
                if left is not None and norm(left.text) not in _NOT_A_VALUE:
                    found.append(left.text)
                break
            continue
        if cell.number is not None or norm(cell.text) in _NOT_A_VALUE:
            if found:
                break
            continue
        found.append(cell.text)
        if len(found) == 2:
            break
    return " | ".join(reversed(found))


def _is_header_row(cells: Sequence[Cell]) -> bool:
    return len(cells) >= 2 and all(c.number is None for c in cells)


# a consolidated share by another name; "operational control" alone is an approach, so it needs a percentage beside it
_SHARE_NAME = re.compile(r"\b(?:operational|financial) control\b.*(?:%|\bpercent)|(?:%|\bpercent(?:age)?) (?:of )?(?:operational |financial )?"
                         r"(?:control|included|inclusion|interest|consolidated|owned|ownership|equity)\b|"
                         r"\b(?:inclusion|interest) ?(?:%|\(%\)|percent)")
_PERCENT = re.compile(r"^(\d+(?:\.\d+)?) ?(?:%|percent)$")


def _share_said(cell: Cell) -> tuple[float, str] | None:
    """A share a cell states, and its unit; None for anything but a number of 0 to 100 or a plain "90%"."""

    printed = _PERCENT.match(norm(cell.text)) if cell.number is None else None
    if printed is not None:
        return (float(printed[1]), "%") if float(printed[1]) <= 100 else None
    if cell.number is None or not 0 <= cell.number <= 100:
        return None
    return cell.number, "fraction" if cell.number <= 1 else "%"


def _names_share(text: str) -> bool:
    kind = classify(text)
    return kind is not None and kind.name == "share" and "approach" not in norm(text)


READ, VEHICLES, DOUBT, UNSURE = "read", "vehicles", "doubt", "unsure"


@dataclass(frozen=True)
class _About:
    """What a row says of itself (``own``) and what it is about in all (``topic``)."""

    own: str
    topic: str
    total: bool = False  # it says it is a total


class _Reader:
    def __init__(self, grid: Grid, lines: Sequence[LineRef], client: str = "") -> None:
        self.lines = list(lines)
        self.facilities = Facilities(lines)
        self.by: dict[tuple[str, str], list[LineRef]] = defaultdict(list)
        for line in lines:
            if line.family:
                self.by[(line.facility, line.family)].append(line)
        self.collected: dict[str, _Collected] = defaultdict(_Collected)
        self.line_cells: set[tuple[str, int]] = set()  # rows that are a calculation line (never a factor table)
        self.month_heads: dict[tuple[str, int, int], str] = {}  # (sheet, header row, column) -> its own text
        self.topics = about.Topics([client, *(n for line in lines for n in line.names)],
                                   [a for _, aliases in FUELS for a in aliases])
        self.names: dict[str, str] = {}  # a table beside another in one sheet is read as a sheet of its own: view -> sheet
        self.views_of: dict[str, list[str]] = defaultdict(list)
        self.grid = side_by_side(grid, self.names)
        for view in self.grid.sheets:
            self.views_of[self.name(view)].append(view)
        self._rows_about: dict[str, dict[int, _About]] = {}
        self._tops: dict[tuple[str, int], list[str]] = {}
        self._all_kinds: dict[tuple[str, int], tuple[dict[int, str], dict[int, Kind | None]]] = {}
        self._fleets: dict[str, set[tuple[str, int | None]]] | None = None  # fuel ("": not said) -> the tables with vehicles
        self._fleet_sites: dict[str, set[str]] = defaultdict(set)  # fuel -> the facilities vehicle rows name ("": none)
        self.fleet_amounts: dict[str, set[float]] = defaultdict(set)
        self._fleet_quantities: dict[str, list[tuple[set[str], float, str | None]]] = defaultdict(list)  # (sites, amount, unit)
        self.blocked: set[str] = set()  # lines with a table, or a part of one, that may be theirs: no total is said
        self.unsaid: set[str] = set()  # lines with a share the workbook has and does not say plainly
        self._shares: dict[str, list[Cell]] | None = None
        self.refused: set[tuple[str, int]] = set()  # (sheet, row): a total that has vehicles in it, or may have
        self._headers: dict[str, dict[int, int | None]] = {}
        self.year: int | None = None  # the reporting year, when known
        self.skipped: set[str] = set()  # sheets of another year, a comparison, budget or plan: no line is read there

    def line_of(self, facility: str | None, family: str | None) -> LineRef | None:
        found = self.by.get((facility or "", family or ""), [])
        return found[0] if len(found) == 1 else None

    # --- what a row is about ----------------------------------------------------------------------------------
    def titles(self, sheet: str, header: int) -> list[Cell]:
        """The lone texts just above a header row, nearest first: a table's title (the last) and its notes."""

        out: list[Cell] = []
        rows = self.grid.rows(sheet)
        for r in reversed(rows[max(0, bisect_left(rows, header) - 7):bisect_left(rows, header)]):
            cells = self.grid.row(sheet, r)
            if _is_header_row(cells) and not out and r == header - 1:
                continue  # a header of two rows
            if len(cells) != 1 or cells[0].number is not None or len(out) == 5:
                break
            out.append(cells[0])
        return out

    def _above(self, sheet: str, header: int) -> list[str]:
        """What a table's notes, title and sheet say, nearest first. A table with no title of its own is under the title of
        the one above it."""

        if (sheet, header) in self._tops:
            return self._tops[(sheet, header)]
        titles = self.titles(sheet, header)
        top = titles[-1].row if titles else header
        said = [self.topics.of(c.text, note=n < len(titles) - 1 and about.is_sentence(c.text)) for n, c in enumerate(titles)]
        rows = self.grid.rows(sheet)
        at = bisect_left(rows, top)
        for row in reversed(rows[max(0, at - 12):at]):  # a heading above a year, or "Prepared by" and a name
            cells = self.grid.row(sheet, row)
            if len(cells) > 2 or any(c.number is not None and not 1990 <= c.number <= 2100 for c in cells):
                if not titles:
                    before = self._header_row(sheet, row)
                    said += self._tops.get((sheet, before if before is not None else -1), [])
                break
            for cell in cells:
                topic = self.topics.of(cell.text) if cell.number is None else about.NEUTRAL
                if topic != about.UNKNOWN:
                    said.append(topic if len(cells) == 1 or topic != about.VEHICLES else about.MIXED)
        self._tops[(sheet, header)] = [*said, self.topics.of(self.name(sheet))]
        return self._tops[(sheet, header)]

    def _head_topic(self, sheet: str, header: int) -> str:
        """What a table's column names say: a "Vehicle ID" is a vehicle's; "Fleet diesel (gal)" beside others leaves a doubt."""

        said: list[str] = []
        for cell in self.grid.row(sheet, header):
            topic = self.topics.of(cell.text)
            if topic in (about.VEHICLES, about.MIXED) and not _ASIDE.search(norm(cell.text)):
                said.append(about.MIXED if classify(cell.text) is not None else topic)
        return about.worst(said)

    def _facts(self, sheet: str) -> dict[int, _About]:
        """What each row is about. A category cell stands for the empty ones below it (merged), a section's heading for the
        rows below it; a total's row is of the table, not of the category above it."""

        if sheet in self._rows_about:
            return self._rows_about[sheet]
        out: dict[int, _About] = {}
        above: dict[int, list[str]] = {}
        header, section, heads, carried = None, about.NEUTRAL, {}, {}  # type: ignore[var-annotated]
        block: list[str] = []  # above rows with no header row of their own (a facility per column)
        total_section = False
        before = -9
        for row in self.grid.rows(sheet):
            cells = self.grid.row(sheet, row)
            header = self._header_row(sheet, row)
            if header is not None and header not in above:
                above[header] = [self._head_topic(sheet, header), *self._above(sheet, header)]
                heads = {c.column: norm(c.text) for c in self.grid.row(sheet, header)}
                section, carried, total_section = about.NEUTRAL, {}, False
            elif header is None and len(cells) > 1 and (not block or (row - before > 2 and self.titles(sheet, row))):
                block = self._tops[(sheet, -1)] = self._above(sheet, row)
            before = row
            top = above[header] if header is not None else block
            if len(cells) == 1 and cells[0].number is None:
                own = self.topics.of(cells[0].text, note=about.is_sentence(cells[0].text))
                total_section = _TOTAL_ONLY.match(norm(cells[0].text)) is not None
                if own in (about.STATIONARY, about.VEHICLES, about.MIXED):
                    section = own
                elif own == about.UNKNOWN or norm(cells[0].text) in ("other", "others"):  # after "Vehicles": theirs or not?
                    section = about.MIXED if section in (about.VEHICLES, about.MIXED) else about.UNKNOWN
                carried = {}
                out[row] = _About(own, about.settle([section, *top]))
                continue
            said: list[str] = []
            noted: list[str] = []
            here = {c.column for c in cells}
            labels = [c for c in cells if c.number is None]
            for cell in cells:
                head = heads.get(cell.column) if header is not None else None
                if cell.number is not None or len(cell.text) > MAX_LABEL_CHARS:
                    continue
                if head and _ASIDE.search(head):
                    if _NOTE_HEAD.search(head) and self.topics.of(cell.text) == about.VEHICLES:
                        noted.append(about.MIXED)  # "for trucks": what it is of, or a remark
                    continue
                kind = classify(head) if head else None
                if kind is not None and kind.name not in ("scope", "activity"):
                    continue
                topic = self.topics.of(cell.text)
                names_line = fuel_family(cell.text) is not None
                if self.facilities.match(cell.text) and not names_line and topic != about.STATIONARY:
                    continue
                if names_line or not head or _CATEGORY_HEAD.search(head):
                    said.append(topic)
                    if not names_line:
                        carried[cell.column] = topic
                elif topic in (about.VEHICLES, about.MIXED):
                    said.append(about.MIXED)  # a column that may say anything: a doubt, not an answer
                elif topic in (about.STATIONARY, about.UNKNOWN):
                    said.append(topic)
            direct = about.worst(said)
            total = direct in (about.NEUTRAL, about.STATIONARY, about.UNKNOWN) and (
                total_section or self._is_total(c for c in labels if self.facilities.match(c.text) is None or fuel_family(c.text)))
            if total:
                out[row] = _About(direct, about.settle([direct if direct != about.UNKNOWN else about.NEUTRAL, *top]), total=True)
                continue
            said += [topic for column, topic in carried.items() if column not in here]
            own = about.worst(said)
            if own != about.STATIONARY:
                own = about.worst([own, *noted])
            out[row] = _About(own, about.settle([own, section, *top]))
            if own == about.NEUTRAL:
                out[row] = replace(out[row], own=section)
        self._footnotes(sheet, out)
        self._rows_about[sheet] = out
        return out

    def _footnotes(self, sheet: str, facts: dict[int, _About]) -> None:
        """A lone text below a table that names vehicles ("Fuel for company trucks") leaves a doubt on the table."""

        rows = self.grid.rows(sheet)
        for n, row in enumerate(rows):
            if facts[row].own not in (about.VEHICLES, about.MIXED) or len(self.grid.row(sheet, row)) != 1:
                continue
            header = self._header_row(sheet, row)
            after = rows[n + 1] if n + 1 < len(rows) else None
            if header is None or (after is not None and len(self.grid.row(sheet, after)) > 1 and after - row <= 2) \
                    or self._heads_a_table(sheet, row):
                continue
            for r in rows[bisect_right(rows, header):n]:
                if facts[r].topic in (about.NEUTRAL, about.UNKNOWN):
                    facts[r] = replace(facts[r], topic=about.MIXED)

    def topic(self, sheet: str, row: int) -> str:
        """What a row of the workbook (its real sheet) is about."""

        return about.worst(self._facts(view)[row].topic for view in self.views_of.get(sheet, [sheet]) if row in self._facts(view))

    def _find_fleets(self) -> dict[str, set[tuple[str, int | None]]]:
        """The tables with a figure of vehicles, by the fuel their rows, their title or their sheet name ("": none)."""

        if self._fleets is not None:
            return self._fleets
        self._fleets = defaultdict(set)
        for view in self.grid.sheets:
            for row, fact in self._facts(view).items():
                if fact.topic not in (about.VEHICLES, about.MIXED):
                    continue
                cells = self.grid.row(view, row)
                header = self._header_row(view, row)
                texts = [c.text for c in cells if c.number is None]
                if header is not None:
                    kinds = self._kinds(view, header)[1]
                    figures = [c for c in cells if c.number and (k := kinds.get(c.column)) is not None and k.name in _FIGURE_KINDS]
                    amounts = [c.number for c in figures if (k := kinds.get(c.column)) is not None and k.name == "activity"]
                else:
                    label = classify(" | ".join(texts)) if texts else None
                    figures = [c for c in cells if c.number] if label is None or label.name in _FIGURE_KINDS else []
                    amounts = [c.number for c in figures] if label is not None and label.name == "activity" else []
                if not figures:
                    continue  # a factor table's row
                families = {f for t in texts if (f := fuel_family(t))}
                if not families:
                    titles = [c.text for c in self.titles(view, header if header is not None else row)]
                    families = {f for t in [*titles, self.name(view)] if (f := _fuel_in(t))} or {""}
                sites = {f for t in texts if (f := self.facilities.match(t))} or {""}
                for family in families:
                    self._fleets[family].add((view, header))
                    self._fleet_sites[family] |= sites
                    if fact.topic == about.VEHICLES:
                        self.fleet_amounts[family] |= {a for a in amounts if a}
                        if (quantity := self._quantity(view, row, header)) is not None:
                            self._fleet_quantities[family].append((sites, *quantity))
        return self._fleets

    def verdict(self, view: str, row: int, line: LineRef, table: int | None, column_topic: str | None = None) -> str:
        """``READ``, ``VEHICLES``, ``DOUBT`` or ``UNSURE`` (a row that does not name stationary equipment beside rows of
        vehicles: it may have them in it): whether the row (or a column's ``column_topic``) of ``table`` (its header row)
        is the line's. A word nobody knows is a doubt only for a fuel vehicles burn and only where something else points to
        vehicles: a row of them in this table, or a table of them elsewhere, with this fuel."""

        fact = self._facts(view).get(row) or _About(about.NEUTRAL, about.NEUTRAL)
        if column_topic is not None:
            fact = _About(column_topic, column_topic)
        if fact.topic == about.VEHICLES:
            return VEHICLES
        if line.family not in _VEHICLE_FUELS:
            return READ
        if fact.topic == about.MIXED:
            return DOUBT
        fleets = self._find_fleets()
        found = fleets.get(line.family or "", set()) | fleets.get("", set())
        if (view, table) in found and not fact.total and fact.own != about.STATIONARY:
            return UNSURE
        if fact.topic == about.STATIONARY or not found - {(view, table)}:
            return READ
        if fact.topic == about.UNKNOWN:
            return DOUBT
        sites = self._fleet_sites.get(line.family or "", set()) | self._fleet_sites.get("", set())
        texts = [self.name(view), *(c.text for c in self.titles(view, table if table is not None else row))]
        if sites & {"", line.facility} and any(about.is_broad(t) for t in texts) and not self._too_small(view, row, line, table):
            return DOUBT  # "Scope 1", "Summary": the vehicles listed elsewhere may be in it
        return READ

    def _quantity(self, view: str, row: int, header: int | None) -> tuple[float, str | None] | None:
        """A row's one quantity and the unit it is in."""

        if header is None:
            return None
        kinds = self._kinds(view, header)[1]
        cells = [(c, k) for column, k in kinds.items() if k is not None and k.name == "activity"
                 and (c := self.grid.get(view, row, column)) is not None and c.number]
        unit = next((c.text for column, k in kinds.items() if k is not None and k.name == "unit"
                     and (c := self.grid.get(view, row, column)) is not None), None)
        return (cells[0][0].number or 0.0, _canonical(unit) or cells[0][1].measure) if len(cells) == 1 else None

    def _too_small(self, view: str, row: int, line: LineRef, table: int | None) -> bool:
        """The row's quantity is less than one the vehicles alone have there, so it cannot have theirs in it."""

        own = self._quantity(view, row, table)
        family = line.family or ""
        return own is not None and own[1] is not None and any(
            sites == {line.facility} and unit == own[1] and amount > own[0]
            for sites, amount, unit in self._fleet_quantities.get(family, []))

    def shares_elsewhere(self, facility: str) -> list[Cell]:
        """The shares stated away from the lines: beside a facility in a list of them, or as a label and its value."""

        if self._shares is None:
            self._shares = defaultdict(list)
            for view in self.grid.sheets:
                if self.name(view) in self.skipped:
                    continue
                for row in self.grid.rows(view):
                    cells = self.grid.row(view, row)
                    if 2 <= len(cells) <= 3 and cells[0].number is None and cells[1].column == cells[0].column + 1 and \
                            any(ch.isdigit() for ch in cells[1].text) and _names_share(cells[0].text):
                        self._shares[""].append(cells[1])
                        continue
                    header = self._header_row(view, row)
                    columns = [c for c in self.grid.row(view, header) if _names_share(c.text)] if header is not None else []
                    if not columns or any(fuel_family(c.text) for c in cells if c.number is None):
                        continue
                    for site in {f for c in cells if c.number is None and (f := self.facilities.match(c.text))}:
                        self._shares[site] += [self.grid.get(view, row, c.column) or Cell(self.name(view), row, c.column, "", None)
                                               for c in columns]
        return self._shares[facility] + self._shares[""]

    def refuses(self, line: LineRef, value_id: str, sheet: str, row: int) -> bool:
        """Whether Sustentra's AI may not take the row for the line either."""

        if self.topic(sheet, row) in (about.VEHICLES, about.MIXED):
            return True
        if value_id in ("share", "total") and line.key in self.unsaid:
            return True
        if value_id.split(".", 1)[0] not in _FIGURES:
            return False
        if (sheet, row) in self.refused or (line.key in self.blocked and not value_id.startswith("activity.record.")):
            return True
        return any(self.verdict(view, row, line, self._header_row(view, row)) != READ
                   for view in self.views_of.get(sheet, [sheet]) if row in self._facts(view))

    def name(self, view: str) -> str:
        return self.names.get(view, view)

    # --- rows -----------------------------------------------------------------------------------------------
    def _labels(self, sheet: str, row: int, header: int | None) -> list[Cell]:
        """A row's texts, without those of a supplier's or a note's column."""

        return [c for c in self.grid.row(sheet, row) if c.number is None and not (
            header is not None and (head := self.grid.get(sheet, header, c.column)) is not None and _PARTY.search(norm(head.text)))]

    def row_lines(self, sheet: str) -> None:
        blocks: dict[int, list[tuple[int, LineRef, Cell, Cell]]] = defaultdict(list)
        doubtful: set[tuple[int, str]] = set()  # (header row, line): one of its rows there cannot be read
        left_out: dict[tuple[int, str], list[int]] = defaultdict(list)  # the line's rows there that are about vehicles
        unsure: dict[tuple[int, str], list[int]] = defaultdict(list)
        above: tuple[int, int, Cell] | None = None  # the last line row: (row, header, its facility cell)
        for row in self.grid.rows(sheet):
            header = self._header_row(sheet, row)
            labels = self._labels(sheet, row, header)
            facilities = [(c, f) for c in labels if (f := self.facilities.match(c.text))]
            fuels = [(c, f) for c in labels if (f := fuel_family(c.text))]
            if facilities:
                self.line_cells.add((self.name(sheet), row))
            if header is None or not fuels:
                continue
            if len({f for _, f in fuels}) > 1 or len({f for _, f in facilities}) > 1:  # whose row it is, is not said
                doubtful |= {(header, named.key) for _, site in facilities for _, family in fuels
                             if (named := self.line_of(site, family)) is not None}
                continue
            merged = not facilities and above is not None and above[:2] == (row - 1, header) and \
                self.grid.get(sheet, row, above[2].column) is None and not self._is_total([fuels[0][0]])
            if merged and above is not None:  # a facility's cell stands for the empty ones below it
                facilities = [(above[2], str(self.facilities.match(above[2].text)))]
                self.line_cells.add((self.name(sheet), row))
            if not facilities:
                continue
            above = (row, header, facilities[0][0])
            line = self.line_of(facilities[0][1], fuels[0][1])
            if line is None:
                continue
            verdict = self.verdict(sheet, row, line, header)
            if merged and any(other.key == line.key for _, other, _, _ in blocks[header]):
                doubtful.add((header, line.key))  # the same fuel again under an empty facility: whose is it?
            elif verdict == READ:
                blocks[header].append((row, line, facilities[0][0], fuels[0][0]))
            elif verdict == VEHICLES:
                left_out[(header, line.key)].append(row)
            elif verdict == UNSURE:
                unsure[(header, line.key)].append(row)
            else:
                doubtful.add((header, line.key))
        for (header, key), them in unsure.items():  # "Combined": the sum of the line's other rows, or not said to be anything
            kept = [r for r, line, _, _ in blocks[header] if line.key == key and not self._facts(sheet)[r].total]
            near = self._sums(sheet, self._kinds(sheet, header)[1])
            if not kept or any(near(r, [*kept, *left_out[(header, key)]]) is None for r in them):
                doubtful.add((header, key))
            self.refused |= {(self.name(sheet), r) for r in them}
        self.blocked |= {key for _, key in doubtful}  # what it holds may be the line's: no other table has the whole
        for header, rows in blocks.items():
            rows = [r for r in rows if (header, r[1].key) not in doubtful]
            heads, kinds = self._kinds(sheet, header)
            by_line: dict[str, list[tuple[int, LineRef, Cell, Cell]]] = defaultdict(list)
            for item in rows:
                by_line[item[1].key].append(item)
            records = any(len(own) > 1 for own in by_line.values()) or any(
                k is not None and k.name == "period" for k in kinds.values()) or _MONTH.match(norm(self.name(sheet))) is not None
            signature = tuple(norm(heads[c]) for c in sorted(heads))
            for key, own in by_line.items():
                totals, single, partial = self._total_and_records(sheet, [r for r, *_ in own], heads, kinds, named=True)
                alone = False
                if left_out[(header, key)]:
                    totals, single, partial = self._without_vehicles(sheet, kinds, totals, single, left_out[(header, key)], partial)
                    alone = not totals and len(single) == 1 and not partial and not any(
                        k is not None and k.name == "period" for k in kinds.values())
                    if not totals and not alone:
                        self.blocked.add(key)
                for row, line, fac, fuel in own:
                    if row in totals or row in single:
                        self._take_row(sheet, row, line, fac, fuel, kinds, (records or partial) and row not in totals and not alone,
                                       signature, (sheet, header, "row"))

    def _sums(self, sheet: str, kinds: Mapping[int, Kind | None]) -> Callable[[int, Sequence[int]], float | None]:
        """How far a row's quantity is from the sum of others', None beyond what rounding explains."""

        columns = [c for c, k in kinds.items() if k is not None and k.name == "activity"] or [
            c for c, k in kinds.items() if k is not None and k.name in _FIGURE_KINDS][:1]

        def near(row: int, rows: Sequence[int]) -> float | None:
            if len(columns) != 1 or not rows:
                return None
            whole, *parts = [self.grid.get(sheet, r, columns[0]) for r in (row, *rows)]
            if whole is None or whole.number is None or any(p is None or p.number is None for p in parts):
                return None
            off = abs(whole.number - math.fsum(p.number or 0.0 for p in parts if p is not None))
            room = 0.51 * _digit(whole) + 0.5 * sum(_digit(p) for p in parts if p is not None)
            return off if off <= room + 1e-9 * abs(whole.number) else None

        return near

    def _without_vehicles(self, sheet: str, kinds: Mapping[int, Kind | None], totals: list[int], rest: list[int],
                          left_out: list[int], partial: bool) -> tuple[list[int], list[int], bool]:
        """A line's total rows and records in a table where rows of it are about vehicles: a total stands only when it is the
        sum of the rows kept, nearer to it than to that sum with the vehicles. One that has them in it is no total of the
        line's, whatever it is called ("Combined")."""

        near = self._sums(sheet, kinds)
        kept = list(rest)
        for row in rest:
            others = [r for r in rest if r != row]
            if near(row, [*others, *left_out]) is not None:
                kept.remove(row)
                self.refused.add((self.name(sheet), row))
        fits = [t for t in totals if (off := near(t, kept)) is not None and (
            (more := near(t, [*kept, *left_out])) is None or off < more)]
        self.refused |= {(self.name(sheet), t) for t in totals if t not in fits}
        explained = all(near(t, [*kept, *left_out]) is not None or near(t, left_out) is not None for t in totals if t not in fits)
        if fits:
            return fits[:1], kept, partial
        return [], kept, partial or not explained or not kept

    def _kinds(self, sheet: str, header: int) -> tuple[dict[int, str], dict[int, Kind | None]]:
        """A header row's text and what it names, per column."""

        if (sheet, header) not in self._all_kinds:
            self._all_kinds[(sheet, header)] = self._kinds_of(sheet, header)
        return self._all_kinds[(sheet, header)]

    def _kinds_of(self, sheet: str, header: int) -> tuple[dict[int, str], dict[int, Kind | None]]:
        heads = self._heads(sheet, header)
        kinds = {col: classify(text) for col, text in heads.items()}
        self.month_heads |= {(sheet, header, col): text.split("|")[-1].strip() for col, text in heads.items()}
        for col, text in heads.items():
            kinds[col] = self._used(text, kinds[col])
        months = any(k is not None and k.name == "month" for k in kinds.values())
        return heads, {col: (Kind("activity") if k is not None and k.name == "annual" and months else
                             None if k is not None and k.name == "annual" else k) for col, k in kinds.items()}

    def _used(self, text: str, kind: Kind | None) -> Kind | None:
        """A quantity's column as this year's use: one of another year, a budget or a contract's volume is not. A year in
        the header of a factor is an edition."""

        clean = norm(text)
        years = {int(y) for y in _YEAR.findall(clean)}
        if years and kind is None:
            kind = classify(_YEAR.sub(" ", clean))
        if kind is None or kind.name not in ("activity", "converted", "mass", "mass_share", "co2e", "sum_co2e", "total",
                                             "co2e_total", "co2e_plain"):
            return kind if not years or kind is None or kind.name != "annual" else None
        if (years and self.year and self.year not in years) or _OTHER_TABLE.search(clean) or (
                kind.name == "activity" and _NOT_USED.search(clean)):
            return None
        return kind

    # --- a table whose title names the line ------------------------------------------------------------------
    def titled_lines(self, sheet: str) -> None:
        for header in self.grid.rows(sheet):
            cells = self.grid.row(sheet, header)
            if len(cells) < 3 or not _is_header_row(cells) or any(
                    self.facilities.match(c.text) or fuel_family(c.text) for c in cells):
                continue
            heads, kinds = self._kinds(sheet, header)
            named = {k.name for k in kinds.values() if k is not None}
            if len(named) < 2 or not named & {"activity", "converted", "mass", "co2e_plain", "co2e_total", "sum_co2e", "total"}:
                continue
            found = self._title_line(sheet, header)
            body = self._body(sheet, header, found[0]) if found is not None else []
            if found is None or not body:
                continue
            line, fac, fuel = found
            verdicts = {self.verdict(sheet, row, line, header) for row in body}
            if verdicts != {READ}:
                if verdicts != {VEHICLES}:
                    self.blocked.add(line.key)  # a part of it may be the line's, or is
                self.refused |= {(self.name(sheet), row) for row in body}
                continue
            last, rest, partial = self._total_and_records(sheet, body, heads, kinds)
            records = bool(last) or len(rest) > 1 or "period" in named or partial
            signature = tuple(norm(heads[c]) for c in sorted(heads))
            self.line_cells |= {(self.name(sheet), row) for row in body}
            if records and rest:
                self.collected[line.key].titled.add((sheet, header))
            for row in sorted(last + rest):
                self._take_row(sheet, row, line, fac, fuel, kinds, records and row not in last, signature,
                               (sheet, header, "title"))

    def _is_total(self, cells: Iterable[Cell]) -> bool:
        """One of a row's labels says it is a total ("Natural gas total", "Annual", "All meters")."""

        return any(c.number is None and not _SUBTOTAL.search(norm(c.text)) and _TOTAL_ROW.search(norm(c.text)) is not None
                   and c.text.strip() for c in cells)

    def _total_and_records(self, sheet: str, body: list[int], heads: Mapping[int, str],
                           kinds: Mapping[int, Kind | None], named: bool = False) -> tuple[list[int], list[int], bool]:
        """A line's rows as its total rows and its records, and whether some row was neither: then what is left is no total.
        A subtotal, an average, a comparison, a row of another year, or one without the label or period the others have
        is not a record. Of several total rows, the one its records add up to. ``named``: every row names the line itself,
        so one without a period is a record all the same."""

        last: list[int] = []
        rest: list[tuple[int, bool, bool]] = []
        partial = False
        year_columns = {c for c, text in heads.items() if _YEAR_HEAD.search(norm(text))}
        aside = {c for c, text in heads.items() if _ASIDE.search(norm(text))}
        amounts = [c for c, k in kinds.items() if k is not None and k.name == "activity"]
        for row in body:
            cells = self.grid.row(sheet, row)
            texts = [c for c in cells if c.number is None and c.column not in aside]
            label = norm(" ".join(c.text for c in texts))
            dates = [c for c in cells if c.column in year_columns or (
                (k := kinds.get(c.column)) is not None and k.name == "period")]
            years = {int(y[1]) for c in dates if (y := _YEAR_ONLY.match(norm(c.text)))}
            if years and self.year and self.year not in years:
                continue
            beside = [norm(c.text) for c in cells if c.number is None and c.column in aside]
            total = self._is_total(texts) or any(_TOTAL_ONLY.match(t) for t in beside)  # not a supplier called "Total Gas"
            says = [norm(c.text) for c in texts if self.facilities.match(c.text) is None] + beside
            if not total and any(_NOT_A_RECORD.search(t) for t in says):
                partial = True
                continue
            if total:
                last.append(row)
            else:
                rest.append((row, bool(label.strip()) or any(c.number is None for c in cells), any(
                    re.search(r"\d", c.text) or _MONTH.match(norm(c.text)) for c in dates)))
        labelled, dated = any(t for _, t, _ in rest) or bool(last), any(p for _, _, p in rest)
        records = [r for r, t, p in rest if (p or not dated) and (t or p or not labelled)]

        def amount(row: int) -> float | None:
            cell = self.grid.get(sheet, row, amounts[0]) if len(amounts) == 1 else None
            return cell.number if cell is not None else None

        def adds_up(row: int, rows: Sequence[int]) -> bool:
            parts, whole = [amount(r) for r in rows], amount(row)
            return whole is not None and len(parts) > 0 and None not in parts and math.isclose(
                sum(p or 0.0 for p in parts), whole, rel_tol=1e-6)

        odd = [r for r, _, _ in rest if r not in records]
        if odd and not last and len(records) > 1 and len(odd) == 1 and odd[0] == max(body) and adds_up(odd[0], records):
            last, odd = odd, []  # the sum of the rows above it, whatever it is called
        elif named:
            records, odd = [r for r, _, _ in rest], []
        if not last and not dated and len(records) > 2 and adds_up(records[-1], records[:-1]):
            return [], [], True  # the last row may be the sum of the others: nothing says it is not
        if len(last) > 1:
            fits = [r for r in last if adds_up(r, records)]
            last = fits[-1:] or last
        return last, records, partial or bool(odd)

    def _title_line(self, sheet: str, header: int) -> tuple[LineRef, Cell, Cell] | None:
        """The line a table's title names, and the cells that name its facility and its fuel. One of each, or none; the
        sheet's name fills in what no title says, where the title names nothing else ("Refrigerant leaks")."""

        titles = self.titles(sheet, header)
        titles = [c for n, c in enumerate(titles) if len(c.text) <= MAX_LABEL_CHARS
                  and (n == len(titles) - 1 or not about.is_sentence(c.text))]
        if not titles:
            return None
        facilities = [(c, f) for c in titles if (f := self.facilities.match(about.stated(c.text)))]
        fuels = [(c, f) for c in titles if (f := _fuel_in(about.stated(c.text)))]
        name = self.name(sheet)
        if all(self.topics.of(c.text) != about.UNKNOWN for c in titles):
            facilities = facilities or [(titles[-1], f) for f in [self.facilities.match(name)] if f]
            fuels = fuels or [(titles[-1], f) for f in [_fuel_in(name)] if f]
        if len({f for _, f in facilities}) != 1 or len({f for _, f in fuels}) != 1:
            return None
        line = self.line_of(facilities[0][1], fuels[0][1])
        if line is None:
            return None
        return line, facilities[0][0], fuels[0][0]

    def _body(self, sheet: str, header: int, line: LineRef) -> list[int]:
        """The table's rows with numbers. None when a row names another facility or fuel, or names the line itself (then
        the rows say what they are, ``row_lines``)."""

        out: list[int] = []
        before = header
        for row in self._after(sheet, header):
            cells = self.grid.row(sheet, row)
            if row - before > 2 or (len(cells) >= 3 and _is_header_row(cells)) or (
                    out and len(cells) == 1 and cells[0].number is None and (_fuel_in(cells[0].text) or self._heads_a_table(sheet, row))):
                break  # another table, or its title
            before = row
            labels = [c.text for c in self._labels(sheet, row, header)]
            facilities = {f for t in labels if (f := self.facilities.match(t))}
            fuels = {f for t in labels if (f := fuel_family(t))}
            if facilities - {line.facility} or fuels - {line.family} or (facilities and fuels):
                return []
            if any(c.number is not None for c in cells):
                out.append(row)
        return out

    def _after(self, sheet: str, row: int) -> Iterator[int]:
        rows = self.grid.rows(sheet)
        for n in range(bisect_right(rows, row), len(rows)):
            yield rows[n]

    def _heads_a_table(self, sheet: str, row: int) -> bool:
        """The next rows are a header: this lone text is the title of another table."""

        for below in self._after(sheet, row):
            cells = self.grid.row(sheet, below)
            if len(cells) == 1 and cells[0].number is None and below - row <= 5:
                continue
            return len(cells) >= 3 and _is_header_row(cells)
        return False

    def _heads(self, sheet: str, header: int) -> dict[int, str]:
        """A header row's text per column; a header row just above it (two or more labels, no numbers) is read with it,
        a blank cell there taking the label on its left (merged): "Emissions" over "CO2" reads "Emissions | CO2"."""

        heads = {c.column: c.text for c in self.grid.row(sheet, header)}
        above = self.grid.row(sheet, header - 1)
        if not _is_header_row(above):
            return heads
        top = {c.column: c.text for c in above}
        out: dict[int, str] = {}
        for column, text in heads.items():
            left = [c for c in sorted(top) if c <= column]
            label = top[left[-1]] if left else None
            out[column] = f"{label} | {text}" if label else text
        return out

    def _header_row(self, sheet: str, row: int) -> int | None:
        """The nearest header row in the 40 rows above."""

        if sheet not in self._headers:
            found: dict[int, int | None] = {}
            last: int | None = None
            for r in self.grid.rows(sheet):
                found[r] = last if last is not None and r - last < 40 else None
                cells = self.grid.row(sheet, r)
                if _is_header_row(cells) and not any(self.facilities.match(c.text) for c in cells):
                    last = r
            self._headers[sheet] = found
        return self._headers[sheet].get(row)

    def _take_row(self, sheet: str, row: int, line: LineRef, fac: Cell, fuel: Cell, kinds: dict[int, Kind | None],
                  records: bool, signature: tuple[str, ...], table: tuple[str, int, str]) -> None:
        got = self.collected[line.key]
        cells = {c.column: c for c in self.grid.row(sheet, row)}
        unit_cell = next((cells[c] for c, k in kinds.items() if k is not None and k.name == "unit" and c in cells), None)
        unit = _canonical(unit_cell.text) if unit_cell else None
        measures = {k.measure for k in kinds.values() if k is not None and k.name == "activity"}
        printed = next(iter(measures)) if unit_cell is None and len(measures) == 1 else None  # "Gallons" over the number
        unit = unit or printed
        identity = [("facility", fac), ("fuel", fuel)] + [
            ("scope", cells[c]) for c, k in kinds.items() if k is not None and k.name == "scope" and c in cells]
        copies = [_Copy(cells[c], k, unit, table=table) for c, k in kinds.items() if k is not None and c in cells
                  and (row, c) not in ((fac.row, fac.column), (fuel.row, fuel.column))]
        copies += [_Copy(Cell(sheet, row, c, "", None), k, unit, table=table) for c, k in kinds.items()
                   if k is not None and k.name == "share" and c not in cells]  # a share's column, and nothing in it
        for gas in GASES:  # a factor whose unit has a column of its own
            of = next((c.cell.text for c in copies if c.kind.name == "ef_unit" and c.kind.gas == gas), None)
            stated = classify(f"{of} factor") if of else None
            if stated is not None and stated.name == "ef" and stated.gas == gas:
                copies = [replace(c, kind=replace(c.kind, numerator=c.kind.numerator or stated.numerator,
                                                  per=c.kind.per or stated.per))
                          if c.kind.name == "ef" and c.kind.gas == gas else c for c in copies]
        texts = [c.text for c in cells.values() if c.number is None]
        if any(is_lower_heating(t) for t in texts):  # the row says so beside the number
            copies = [replace(c, kind=replace(c.kind, lower=True))
                      if c.kind.name in ("ef", "converted") and not c.kind.higher else c for c in copies]
        if any(_says_lower(t) for t in texts):  # a heat content with a row against its header is in doubt
            copies = [replace(c, kind=replace(c.kind, lower=True, higher=False)) if c.kind.name == "heat" else c
                      for c in copies]
        elif any(says_higher_basis(t) for t in texts):
            copies = [replace(c, kind=replace(c.kind, higher=True))
                      if c.kind.name == "heat" and not c.kind.lower else c for c in copies]
        if unit_cell is not None and got.unit_text is None:
            got.unit_text = unit_cell.text
        elif printed is not None and got.unit_text is None:
            got.unit_text = printed
        if records:
            used = [c for c in copies if c.kind.name == "activity" and c.cell.number is not None]
            if len(used) == 1:
                got.recorded[table].append(used[0])
            if got.records_source is None:
                got.records_source = signature
            if got.records_source != signature:
                return
            if not any(c.kind.name == "period" for c in copies) and _MONTH.match(norm(self.name(sheet))):
                copies = [replace(c, period=(self.name(sheet), None)) if c.kind.name == "activity" else c for c in copies]
            got.records.append(copies)
            if got.records_identity is None:
                got.records_identity = identity
            return
        if got.identity is None:
            got.identity = identity
        got.tables.add(table)
        months = [c for c in copies if c.kind.name == "month"]
        if months and (got.records_source is None or got.records_source == signature):
            got.records_source = signature
            got.records.extend([_Copy(c.cell, Kind("activity"), c.unit, (self.month_heads[(table[0], table[1], c.cell.column)],
                                                                         None), table=table)] for c in months)
        for copy in copies:
            if copy.kind.name != "month":
                got.totals[copy.kind.name if copy.kind.gas is None else f"{copy.kind.name}.{copy.kind.gas}"].append(copy)

    # --- columns ---------------------------------------------------------------------------------------------
    def column_lines(self, sheet: str) -> None:
        rows = self.grid.rows(sheet)
        for index, row in enumerate(rows):
            heads = self._facility_cells(sheet, row)
            if not heads:
                continue
            for fuel_row in rows[index + 1:index + 4]:
                if fuel_row - row > 3:
                    break
                fuels = {c.column: (c, f) for c in self.grid.row(sheet, fuel_row) if c.number is None
                         and (f := fuel_family(c.text))}
                if not fuels:
                    continue
                columns = self._columns(sheet, row, heads, fuels)
                if len(columns) >= 2 or (columns and len(heads) >= 2):
                    self._take_columns(sheet, row, fuel_row, columns)
                break

    def _facility_cells(self, sheet: str, row: int) -> dict[int, tuple[Cell, str]]:
        return {c.column: (c, f) for c in self.grid.row(sheet, row) if c.number is None
                and (f := self.facilities.match(c.text))}

    def _columns(self, sheet: str, row: int, heads: dict[int, tuple[Cell, str]],
                 fuels: dict[int, tuple[Cell, str]]) -> dict[int, tuple[LineRef, Cell, Cell]]:
        out: dict[int, tuple[LineRef, Cell, Cell]] = {}
        for column, (fuel_cell, family) in sorted(fuels.items()):
            head = heads.get(column)
            if head is None and self.grid.get(sheet, row, column) is None:
                left = [c for c in sorted(heads) if c < column]
                between = left and all(self.grid.get(sheet, row, c) is None for c in range(left[-1] + 1, column))
                head = heads[left[-1]] if left and between else None
            if head is None:
                continue
            line = self.line_of(head[1], family)
            if line is not None:
                out[column] = (line, head[0], fuel_cell)
        return out

    def _read_columns(self, sheet: str, head_row: int, fuel_row: int, columns: dict[int, tuple[LineRef, Cell, Cell]]
                      ) -> dict[int, tuple[LineRef, Cell, Cell]]:
        """The columns that are about stationary equipment, by their own texts, then the table's title and its sheet. A line
        with a doubtful column is left out whole."""

        first = min(columns)
        said: dict[int, list[str]] = {c: [self.topics.of(fuel.text)] for c, (_, _, fuel) in columns.items()}
        carried: str | None = None
        for row in [head_row - 1, *range(head_row + 1, fuel_row), *self._after(sheet, fuel_row)]:
            if row > fuel_row + 1 and self._facility_cells(sheet, row):
                break
            cells = self.grid.row(sheet, row)
            label = norm(" ".join(c.text for c in cells if c.column < first))
            kind = classify(label) if label else None
            if _ASIDE.search(label) or (kind is not None and kind.name not in ("scope", "activity")):
                continue
            carried = None
            for column in sorted(columns):
                cell = self.grid.get(sheet, row, column)
                if cell is not None and cell.number is None and len(cell.text) <= MAX_LABEL_CHARS:
                    carried = self.topics.of(cell.text)
                elif cell is not None:
                    carried = None
                if carried is None or (carried in (about.UNKNOWN, about.NEUTRAL) and not _CATEGORY_HEAD.search(label)):
                    continue
                said[column].append(carried if row < fuel_row or not label or _CATEGORY_HEAD.search(label) else about.MIXED
                                    if carried == about.VEHICLES else carried)
        above = self._above(sheet, head_row)
        own = {c: about.worst(texts) for c, texts in said.items()}
        verdicts = {c: self.verdict(sheet, fuel_row, columns[c][0], head_row, about.settle([own[c], *above])) for c in columns}
        out: dict[int, tuple[LineRef, Cell, Cell]] = {}
        for column, named in columns.items():
            key = named[0].key
            others = {c for c in columns if columns[c][0].key == key}
            if any(verdicts[c] == DOUBT for c in others) or (any(verdicts[c] == VEHICLES for c in others) and any(
                    verdicts[c] == READ and own[c] != about.STATIONARY for c in others)):
                self.blocked.add(key)  # "Vehicles" beside "Total": the one has the other in it
            elif verdicts[column] == READ:
                out[column] = named
        return out

    def _take_columns(self, sheet: str, head_row: int, fuel_row: int,
                      columns: dict[int, tuple[LineRef, Cell, Cell]]) -> None:
        first = min(columns)
        columns = self._read_columns(sheet, head_row, fuel_row, columns)
        if not columns:
            return
        section = ""
        blank = 0
        for row in self._after(sheet, fuel_row):
            cells = {c.column: c for c in self.grid.row(sheet, row)}
            if row > fuel_row + 1 and self._facility_cells(sheet, row):
                break  # another table
            label = " | ".join(c.text for col, c in sorted(cells.items()) if col < first)
            values = {col: c for col, c in cells.items() if col in columns}
            if not cells:
                blank += 1
                if blank > 3:
                    break
                continue
            blank = 0
            if label and not values:
                section = label
                continue
            kind = classify(f"{section} | {label}" if section else label)
            if kind is None or not label:
                continue
            if self.topics.of(label) in (about.VEHICLES, about.MIXED) or (section and self.topics.of(section) in (
                    about.VEHICLES, about.MIXED) and self.topics.of(label) != about.STATIONARY):
                if kind.name in _FIGURE_KINDS:  # a part of the line's is of vehicles, so another row may have both
                    self.blocked |= {columns[c][0].key for c in values if columns[c][0].family in _VEHICLE_FUELS}
                continue
            for column, cell in values.items():
                line, fac, fuel = columns[column]
                got = self.collected[line.key]
                got.tables.add((sheet, head_row, "column"))
                if got.identity is None:
                    got.identity = [("facility", fac), ("fuel", fuel)]
                if kind.name == "scope":
                    got.identity.append(("scope", cell))
                    continue
                if kind.name == "unit":
                    got.unit_text = got.unit_text or cell.text
                    continue
                got.totals[kind.name if kind.gas is None else f"{kind.name}.{kind.gas}"].append(
                    _Copy(cell, kind, table=(sheet, head_row, "column")))
                if kind.name == "activity" and kind.measure:
                    got.unit_text = got.unit_text or kind.measure


# --- deciding ---------------------------------------------------------------------------------------------------
# what adds a line's records up, as quantities or emissions (factors and heat contents are rates, not totals)
_TOTAL_KINDS = ("activity", "converted", "total", "sum_co2e", "co2e_total", "co2e_plain", "mass", "mass_share", "co2e")
def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def _pick(copies: Sequence[_Copy]) -> tuple[_Copy | None, list[_Copy], bool]:
    """(the copy to link, the other copies, ambiguous). Numbers only; copies that disagree are ambiguous."""

    numbers = [c for c in copies if c.cell.number is not None]
    if not numbers:
        return None, [], False
    first = numbers[0]
    if all(_same(c.cell.number or 0.0, first.cell.number or 0.0) for c in numbers):
        return first, numbers[1:], False
    return None, numbers, True


def _rate_unit(kind: Kind, unit: str | None) -> str | None:
    """A heat content's unit as the header prints it ("Btu/gal"); "per unit" is the activity's own unit. None when the
    header prints no unit of energy, or one per something that is no unit here: never assumed."""

    if kind.energy is None or kind.per is None:
        return None
    if kind.per in ("ton", "tons"):  # short or metric: not said
        return f"{kind.energy}/ton"
    per = unit if kind.per in ("unit", "units") else _canonical(kind.per)
    return f"{kind.energy}/{per.replace('_', ' ')}" if per else None


def _found(value_id: str, cell: Cell, reason: str, *, unit: str | None, others: Iterable[_Copy | Cell] = (),
           parts: tuple[tuple[str, str, str], ...] = (), unit_assumed: bool = False) -> Found:
    also = []
    for other in others:
        c = other.cell if isinstance(other, _Copy) else other
        if (c.sheet, c.ref) != (cell.sheet, cell.ref) and (c.sheet, c.ref) not in also:
            also.append((c.sheet, c.ref))
    value: float | str = cell.number if cell.number is not None else cell.text
    return Found(value_id, value, unit, cell.sheet, cell.ref, cell.text, ORIGIN, reason, tuple(also), parts, unit_assumed)


# a collected kind -> the value id an ambiguity is listed under (kinds with a gas are already "<kind>.<gas>", the value
# id); unit, period, month, basis and source text are not values, and a heat content may be an HHV or a conversion
_KIND_VALUE = {"activity": "activity.total", "converted": "activity.converted", "carbon": "carbon_content",
               "share": "share", "sum_co2e": "sum_co2e", "co2e_plain": "sum_co2e", "total": "total",
               "co2e_total": "total"}


_TONNES = {"t": 1.0, "kt": 1000.0, "kg": 0.001, "g": 1e-6, "lb": 0.00045359237}


def _scale(copy: _Copy, unit: str | None) -> float:
    if copy.kind.unit:
        return _TONNES[copy.kind.unit]
    own = copy.unit or unit
    if copy.kind.name == "activity" and own:  # any one unit of its kind will do: the copies are only compared
        base = {fuel_units.LIQUID_VOLUME: "gal", fuel_units.GAS_VOLUME: "scf", fuel_units.ENERGY: "MMBtu"}.get(
            fuel_units.dimension_of(own))
        return fuel_units.convert_exact(1, own, base) if base else 1.0
    return 1.0


def _amount(copy: _Copy, unit: str | None) -> float:
    return (copy.cell.number or 0.0) * _scale(copy, unit)


def _step(copy: _Copy, unit: str | None) -> float:
    """What one of the last digit its cell shows is worth: a figure rounded in a summary is the same figure."""

    return _digit(copy.cell) * _scale(copy, unit)


def _digit(cell: Cell) -> float:
    """What one of the last digit a cell shows is worth."""

    mantissa, _, power = cell.text.strip().casefold().partition("e")
    return float(10.0 ** (int(power or 0) - len(mantissa.partition(".")[2])))


def _fraction(share: tuple[float, str]) -> float:
    return share[0] if share[1] == "fraction" else share[0] / 100.0


class _Decider:
    def __init__(self, reader: _Reader, grid: Grid, reporting: periods.Span | None = None) -> None:
        self.r = reader
        self.reporting = reporting
        self.grid = grid
        self._factors: dict[str, list[Cell]] | None = None  # the numbers of the rows that name one fuel and no line
        self._conversions: list[tuple[str, str, Cell]] | None = None

    def line(self, line: LineRef, got: _Collected, out: LineLocated) -> None:
        unit = _canonical(got.unit_text)  # the workbook's own unit, never the line's
        if len(got.tables) > 1:
            self._one_table(got, unit)
        if self._is_a_fleets(line, got):
            out.refused |= {f"{c.cell.sheet}!{c.cell.row}" for copies in got.totals.values() for c in copies}
            got.records = []
            self.r.blocked.add(line.key)
        elif not self._records_agree(got, unit):
            self.r.blocked.add(line.key)
        if line.key in self.r.blocked:  # some of it is not said to be the line's, or not all of it is here
            for name in [n for n in got.totals if n.split(".")[0] in _FIGURE_KINDS]:
                copies = got.totals.pop(name)
                if (value_id := _KIND_VALUE.get(name, name if "." in name else None)) is not None:
                    out.ambiguous.setdefault(value_id, []).extend((c.cell.sheet, c.cell.ref) for c in copies)
        if len(got.tables) > 1:  # the line is in two totals tables: which one is this year's is not said
            for name, copies in got.totals.items():
                value_id = _KIND_VALUE.get(name, name if "." in name else None)
                if value_id is not None and copies:
                    out.ambiguous.setdefault(value_id, []).extend((c.cell.sheet, c.cell.ref) for c in copies)
            got.totals = defaultdict(list)
            got.identity = None
        self._totals_beside_records(got, unit)
        identity = got.identity or got.records_identity
        if identity:
            facility = next(c for w, c in identity if w == "facility")
            fuel = next(c for w, c in identity if w == "fuel")
            parts = tuple((w, c.sheet, c.ref) for w, c in identity)
            out.found["identity"] = Found("identity", facility.text, None, facility.sheet, facility.ref, facility.text,
                                          ORIGIN, f"the row or column naming the line: {facility.text} / {fuel.text}",
                                          (), parts)
        self._single(got, "activity", "activity.total", unit, out, "the line's activity total")
        self._records(got, unit, out)
        self._heat(got, unit, out)
        lower = any(c.kind.lower for c in got.totals.get("converted", []))
        self._single(got, "converted", "activity.converted", "MMBtu (LHV)" if lower else "MMBtu", out,
                     "the line's converted activity")
        self._converted_as_printed(out)
        self._single(got, "carbon", "carbon_content", None, out, "the line's carbon content")
        self._stated_conversion(unit, out)
        for gas in GASES:
            self._ef(line, got, gas, unit, out)
            self._output(got, f"mass.{gas}", f"mass.{gas}", False, out, "the line's mass, before the share")
            self._output(got, f"co2e.{gas}", f"co2e.{gas}", True, out, "the line's mtCO2e, before the share")
            self._output(got, f"mass_share.{gas}", f"mass_share.{gas}", False, out, "the line's mass after the share")
        self._share(line, got, out)
        # which CO2e is before the share and which after: only what the headers say
        explicit_total, explicit_sum = got.totals.get("total"), got.totals.get("sum_co2e")
        totalled, plain = got.totals.get("co2e_total"), got.totals.get("co2e_plain")
        total_from = "total" if explicit_total else "co2e_total" if totalled and not plain else None
        sum_from = "sum_co2e" if explicit_sum else "co2e_plain" if plain else \
            "co2e_total" if totalled and explicit_total else None
        if sum_from:
            self._output(got, sum_from, "sum_co2e", True, out, "the gases added, before the share")
        if total_from == "co2e_total" and line.key in self.r.unsaid:
            total_from = None
        if total_from:
            self._output(got, total_from, "total", True, out, "the line total after the share")

    def _share(self, line: LineRef, got: _Collected, out: LineLocated) -> None:
        """The line's share, and whether the workbook has one that is not said: then no CO2e is its total after the share."""

        recorded = [c for record in got.records for c in record if c.kind.name == "share"]
        given = [c for c in got.totals.get("share", []) if c.cell.text] or [c for c in recorded if c.cell.text]
        said = [_share_said(c.cell) for c in given]
        first = said[0] if said else None
        if first is not None and all(s is not None and _same(_fraction(s), _fraction(first)) for s in said):
            out.found["share"] = replace(_found("share", given[0].cell, "the line's consolidated share", unit=first[1],
                                                others=given[1:]), value=first[0])
            return
        unsaid = [c.cell for c in given or [*got.totals.get("share", []), *recorded]] or [
            c for c in self.r.shares_elsewhere(line.facility) if (s := _share_said(c)) is None or not _same(_fraction(s), 1.0)]
        if unsaid:
            out.ambiguous["share"] = [(c.sheet, c.ref) for c in unsaid]
            self.r.unsaid.add(line.key)

    @staticmethod
    def _totals_beside_records(got: _Collected, unit: str | None) -> None:
        """A line with records of its own takes its totals from their tab and table, or from a table whose quantity
        is what those records add up to (a year's table over monthly logs). Any other table gives none."""

        records = [c for record in got.records for c in record if c.kind.name == "activity" and c.cell.number is not None]
        if not records:
            return
        home = {c.table for c in records}
        sums = [math.fsum(_amount(c, unit) for c in records)]
        if got.recorded:
            sums.append(math.fsum(_amount(c, unit) for cs in got.recorded.values() for c in cs))
        theirs = {c.table for c in got.totals.get("activity", []) if c.cell.number is not None
                  and any(adds_up(_amount(c, unit), s) for s in sums)}
        if len(home) == 1:
            theirs |= home
        for name, copies in list(got.totals.items()):
            if name.split(".")[0] in _TOTAL_KINDS:
                got.totals[name] = [c for c in copies if c.table in theirs]
        if not got.tables <= theirs | home:
            got.identity = None

    def _is_a_fleets(self, line: LineRef, got: _Collected) -> bool:
        """The figure is the one a table of vehicles gives for this fuel, and nothing says it is of stationary equipment."""

        if line.family not in _VEHICLE_FUELS:
            return False
        self.r._find_fleets()  # noqa: SLF001
        theirs = self.r.fleet_amounts.get(line.family or "", set()) | self.r.fleet_amounts.get("", set())
        return any(c.cell.number is not None and any(_same(c.cell.number, t) for t in theirs)
                   and self.r.topic(c.cell.sheet, c.cell.row) != about.STATIONARY for c in got.totals.get("activity", []))

    @staticmethod
    def _records_agree(got: _Collected, unit: str | None) -> bool:
        """A total and the records of other tables: they add up to it (one of the tables, or all), or the total is of a part."""

        totals = [c for c in got.totals.get("activity", []) if c.cell.number is not None]
        sums = {t: math.fsum(_amount(c, unit) for c in cs) for t, cs in got.recorded.items() if t not in got.tables}
        if not totals or not sums:
            return True
        whole = _amount(totals[0], unit)
        return any(math.isclose(whole, s, rel_tol=0.005) for s in (*sums.values(), math.fsum(sums.values())))

    @staticmethod
    def _one_table(got: _Collected, unit: str | None) -> None:
        """A line with a table of its own (its title names it) and a row in a summary is read from its own table when the two
        state the same figures; the summary fills in what it leaves out. Any figure that differs leaves them as they are."""

        own_tables = [t for t in got.tables if t[2] == "title"]
        if len(own_tables) != 1:
            return
        [most] = own_tables
        agreed = False
        for copies in got.totals.values():
            numbers = [(_amount(c, unit), _step(c, unit), c.table) for c in copies if c.cell.number is not None]
            for n, (value, step, table) in enumerate(numbers):
                for other, other_step, other_table in numbers[n + 1:]:
                    if table == other_table:
                        continue
                    if abs(value - other) > max(step, other_step) / 2 + 1e-9 * abs(value):
                        return
                    agreed = agreed or (value != 0 and math.isclose(value, other, rel_tol=0.01))
        if not agreed:
            return
        for name, copies in got.totals.items():
            own = [c for c in copies if c.table == most]
            got.totals[name] = own or [c for c in copies if c.table == copies[0].table]
        got.tables = {most}

    def _output(self, got: _Collected, name: str, value_id: str, co2e: bool, out: LineLocated, reason: str) -> None:
        """An output (mass, CO2e) in the unit its header prints; one that prints none is left out, never assumed."""

        copies = got.totals.get(name, [])
        units = {c.kind.unit for c in copies}
        if not copies or None in units or len(units) != 1:
            return
        unit = next(iter(units))
        picked, others, ambiguous = _pick(copies)
        if ambiguous:
            out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
        elif picked is not None:
            out.found[value_id] = _found(value_id, picked.cell, reason, unit=f"{unit} CO2e" if co2e else unit,
                                         others=others)

    def _single(self, got: _Collected, name: str, value_id: str, unit: str | None, out: LineLocated,
                reason: str) -> None:
        picked, others, ambiguous = _pick(got.totals.get(name, []))
        if ambiguous:
            out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
        elif picked is not None:
            out.found[value_id] = _found(value_id, picked.cell, reason, unit=unit, others=others)

    def _converted_as_printed(self, out: LineLocated) -> None:
        """MMBtu is this reader's own word for a converted activity: marked assumed where no header or row prints it."""

        found = out.found.get("activity.converted")
        place = parse_a1(found.cell) if found else None
        if found is None or place is None:
            return
        texts = [_header_above(self.grid, found.sheet, *place, depth=place[0])]  # a long log: the whole column
        texts += [c.text for c in self.grid.row(found.sheet, place[0]) if c.number is None]
        if not any(fuel_units.unit_named(t) == "MMBtu" for t in texts if t):
            out.found["activity.converted"] = replace(found, unit_assumed=True)

    def _records(self, got: _Collected, unit: str | None, out: LineLocated) -> None:
        if len(got.titled) > 1:
            return  # two tables of records: a second meter, or the same bills again. Which is not said
        kept = [(record, c) for record in got.records for c in record
                if c.kind.name == "activity" and c.cell.number is not None]
        cells = [c for _, c in kept]
        if any(len({c.cell.number for r, c in kept if r is record}) > 1 for record in got.records):
            return  # two quantities on one record: which is the use is not said
        total = out.found.get("activity.total")
        adds_up = isinstance(total, Found) and isinstance(total.value, float) and \
            _same(sum(c.cell.number or 0.0 for c in cells), total.value)
        for n, (record, copy) in enumerate(kept, start=1):
            record_unit = copy.unit or (unit if adds_up else None)
            printed = [copy.period] if copy.period else [(c.cell.text, c.kind.role) for c in record if c.kind.name == "period"]
            out.found[f"activity.record.{n}"] = replace(
                _found(f"activity.record.{n}", copy.cell, "an activity record", unit=record_unit),
                period=periods.of_record(printed, self.reporting))

    def _heat(self, got: _Collected, unit: str | None, out: LineLocated) -> None:
        line_level = [c for c in got.totals.get("heat", []) if c.cell.number is not None]
        per_record = [c for record in got.records for c in record if c.kind.name == "heat" and c.cell.number is not None]
        def fixed_of(copy: _Copy) -> float | None:
            """The fixed conversion of the activity unit, when an energy unit is what is counted."""

            copy_unit = copy.unit or unit
            if not copy_unit or fuel_units.dimension_of(copy_unit) != fuel_units.ENERGY:
                return None
            into = fuel_units.canonical_unit(copy.kind.energy or "MMBtu")
            return fuel_units.convert_exact(1, copy_unit, into) if into else None

        def on_lower(copy: _Copy) -> bool:
            if copy.kind.lower or copy.kind.higher:
                return copy.kind.lower
            fixed = fixed_of(copy)
            if fixed is not None and _same(copy.cell.number or 0.0, fixed):
                return False  # a unit conversion, not a heat content
            return self.r.grid.mentions_lower()

        lower = [c for c in (line_level or per_record) if on_lower(c)]
        line_level, per_record = [c for c in line_level if not on_lower(c)], [c for c in per_record if not on_lower(c)]
        for n, copy in enumerate(lower, start=1):
            out.found[f"lhv.{n}"] = _found(f"lhv.{n}", copy.cell, "a lower (net) heating value",
                                           unit=_rate_unit(copy.kind, copy.unit or unit))
        conversions: list[_Copy] = []
        hhvs: list[_Copy] = []
        for copy in line_level + per_record:
            copy_unit = copy.unit or unit
            fixed = fixed_of(copy)
            if fixed is not None and _same(copy.cell.number or 0.0, fixed):
                conversions.append(copy)
            elif copy_unit is None and any(_same(copy.cell.number or 0.0, v) for v in (0.1, 1.0, 1e-6, 0.001)):
                continue  # could be a fixed conversion of a unit not printed: left out
            elif copy in line_level or not line_level:
                hhvs.append(copy)
        if conversions:
            picked, others, ambiguous = _pick(conversions)
            if picked is not None:
                out.found["unit_conversion"] = _found(
                    "unit_conversion", picked.cell, "the fixed conversion of the activity unit to MMBtu",
                    unit=f"{picked.kind.energy or 'MMBtu'}/{picked.unit or unit}", others=others)
        for n, copy in enumerate(hhvs, start=1):
            rate = _rate_unit(copy.kind, copy.unit or unit)
            out.found[f"hhv.{n}"] = _found(f"hhv.{n}", copy.cell, "a heat content", unit=rate)

    def _ef(self, line: LineRef, got: _Collected, gas: str, unit: str | None, out: LineLocated) -> None:
        copies = got.totals.get(f"ef.{gas}", []) + [c for record in got.records for c in record
                                                    if c.kind.name == "ef" and c.kind.gas == gas]
        picked, others, ambiguous = _pick(copies)
        value_id = f"ef.{gas}"
        if ambiguous:
            out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
            return
        family = line.family or ""
        basis = self._basis(got)
        if picked is not None and picked.cell.number is not None:
            siblings = {g: p.cell.number for g in GASES if g != gas
                        for p in [_pick(got.totals.get(f"ef.{g}", []) + [c for record in got.records for c in record
                                                                          if c.kind.name == "ef" and c.kind.gas == g])[0]]
                        if p is not None and p.cell.number is not None}
            table = self._factor_cell(family, gas, picked.cell.number, siblings)
            if table is not None:
                cell, row_basis = table
                kind = picked.kind
                header = classify(_header_above(self.grid, cell.sheet, cell.row, cell.column) + " factor")
                if (header is not None and header.lower) or any(
                        is_lower_heating(c.text) for c in self.grid.row(cell.sheet, cell.row)):
                    kind = replace(kind, lower=True)
                if kind.numerator is None and header is not None:  # the table's own header may print the mass
                    kind = replace(kind, numerator=header.numerator)
                out.found[value_id] = _found(value_id, cell, "the factor table row this line's factor is copied from",
                                             unit=self._ef_unit(gas, kind, row_basis or basis, unit),
                                             others=[picked, *others],
                                             unit_assumed=self._assumes(kind, row_basis or basis, got.unit_text))
                return
            out.found[value_id] = _found(value_id, picked.cell, "the factor on the line's calculation",
                                         unit=self._ef_unit(gas, picked.kind, basis, unit), others=others,
                                         unit_assumed=self._assumes(picked.kind, basis, got.unit_text))
            return
        self._ef_by_mass(family, got, gas, unit, out)

    def _stated_conversion(self, unit: str | None, out: LineLocated) -> None:
        """The conversion of the activity's unit to MMBtu, from the workbook's own list ("Therms to MMBtu | 0.1"), where it
        is what turns the line's activity into its converted activity."""

        total, converted = out.found.get("activity.total"), out.found.get("activity.converted")
        if "unit_conversion" in out.found or total is None or converted is None or unit in (None, "MMBtu") \
                or fuel_units.dimension_of(str(unit)) != fuel_units.ENERGY or converted.unit != "MMBtu":
            return
        fits: list[Cell] = []
        if self._conversions is None:
            self._conversions = [(pair[1], pair[2], c) for c in self.grid.all_cells()
                                 if c.number is None and (pair := _CONVERSION.match(norm(c.text)))]
        for a, b, cell in self._conversions:
            if _canonical(a) != unit or _canonical(b) != "MMBtu":
                continue
            value = next((c for c in self.grid.row(cell.sheet, cell.row) if c.column > cell.column and c.number), None)
            if value is not None and math.isclose(float(total.value) * (value.number or 0.0), float(converted.value), rel_tol=1e-4):
                fits.append(value)
        if fits and all(_same(c.number or 0.0, fits[0].number or 0.0) for c in fits):
            out.found["unit_conversion"] = _found(
                "unit_conversion", fits[0], "the conversion the workbook lists, which gives its converted activity",
                unit=f"MMBtu/{unit}", others=fits[1:])

    def _ef_by_mass(self, family: str, got: _Collected, gas: str, unit: str | None, out: LineLocated) -> None:
        """The factor of a line that states its activity and its mass and no factor: the factor table's cell for the fuel
        that turns the one into the other. Nothing when none does."""

        mass = _pick([c for c in got.totals.get(f"mass.{gas}", []) if c.kind.unit])[0]
        amounts = {str(f.unit): float(f.value) for f in (out.found.get("activity.converted"), out.found.get("activity.total"))
                   if f is not None and f.unit and not isinstance(f.value, str)}
        if mass is None or not mass.cell.number or not amounts:
            return
        fits: list[tuple[Cell, str]] = []
        for cell in self._factor_cells(family):
            if not cell.number:
                continue
            kind = self._table_kind(cell, gas)
            if kind is None or kind.numerator is None or kind.lower:
                continue
            rate = self._ef_unit(gas, kind, self._row_basis(cell.sheet, cell.row, family) if kind.per is None else None, None)
            amount = amounts.get(rate.split("/", 1)[1]) if rate else None
            if rate and amount is not None and math.isclose(
                    amount * cell.number * _TONNES[rate.split("/", 1)[0]], _amount(mass, unit), rel_tol=1e-4):
                fits.append((cell, rate))
        if fits and all(_same(c.number or 0.0, fits[0][0].number or 0.0) and r == fits[0][1] for c, r in fits):
            value_id = f"ef.{gas}"
            out.found[value_id] = _found(value_id, fits[0][0], "the factor table row that gives this line's mass from its activity",
                                         unit=fits[0][1], others=[c for c, _ in fits[1:]])

    def _table_kind(self, cell: Cell, gas: str) -> Kind | None:
        """What a factor table's cell is, its unit from its header or from the unit column of its gas."""

        kind = classify(_header_above(self.grid, cell.sheet, cell.row, cell.column) + " factor")
        if kind is None or kind.name != "ef" or kind.gas != gas:
            return None
        for other in self.grid.row(cell.sheet, cell.row):
            if other.number is not None or (kind.numerator and kind.per):
                continue
            head = classify(_header_above(self.grid, other.sheet, other.row, other.column, depth=40))
            stated = classify(f"{other.text} factor") if head == Kind("ef_unit", gas) else None
            if stated is not None and stated.name == "ef" and stated.gas == gas:
                kind = replace(kind, numerator=kind.numerator or stated.numerator, per=kind.per or stated.per)
        return kind

    def _basis(self, got: _Collected) -> str | None:
        texts = [c.cell.text for c in got.totals.get("basis", [])] + [
            c.cell.text for record in got.records for c in record if c.kind.name == "basis"]
        return texts[0] if texts else None

    @staticmethod
    def _assumes(kind: Kind, basis: str | None, unit: str | None = None) -> bool:
        """True when ``_ef_unit`` had to take something the workbook does not print: the mass, or which ton. A "per
        unit" header takes its per from the line's unit text, so that text counts too."""

        words = {norm(basis or "").replace("per ", "").strip(), kind.per}
        if kind.per == "unit":
            words.add(norm(unit or "").strip())
        return kind.numerator is None or bool(words & {"ton", "tons"})

    @staticmethod
    def _ef_unit(gas: str, kind: Kind, basis: str | None, unit: str | None) -> str | None:
        numerator = {"lbs": "lb"}.get(kind.numerator or "", kind.numerator) or ("kg" if gas == "CO2" else "g")
        per = None
        if basis:
            words = norm(basis).replace("per ", "").strip()
            per = _canonical(words) or ("MMBtu" if "mmbtu" in words else None)
        if per is None and kind.per and kind.per != "unit":
            per = _canonical(kind.per) or ("MMBtu" if kind.per == "mmbtu" else None)
        if per is None and kind.per == "unit":
            per = unit
        lower = " (LHV)" if kind.lower or is_lower_heating(basis) else ""  # not a factor to use with an HHV
        return f"{numerator}/{per}{lower}" if per else None

    def _factor_cells(self, family: str) -> list[Cell]:
        if self._factors is None:
            self._factors = defaultdict(list)
            for sheet in self.grid.sheets:
                for row in self.grid.rows(sheet):
                    fuel = None if (sheet, row) in self.r.line_cells else self._row_fuel(sheet, row)
                    if fuel is not None and self.r.topic(sheet, row) != about.VEHICLES:
                        self._factors[fuel] += [c for c in self.grid.row(sheet, row) if c.number is not None]
        return self._factors.get(family, [])

    def _row_fuel(self, sheet: str, row: int) -> str | None:
        families = {f for c in self.grid.row(sheet, row) if c.number is None and (f := fuel_family(c.text))}
        return next(iter(families)) if len(families) == 1 else None

    def _row_basis(self, sheet: str, row: int, family: str) -> str | None:
        for cell in self.grid.row(sheet, row):
            if cell.number is None and fuel_family(cell.text) is None:
                words = norm(cell.text).replace("per ", "")
                if _canonical(words) or words == "mmbtu":
                    return cell.text
        return None

    def _factor_cell(self, family: str, gas: str, value: float, siblings: Mapping[str, float | None]
                     ) -> tuple[Cell, str | None] | None:
        """The factor table cell a line's factor was copied from: same fuel on the row, the gas in its header, the
        same number; the other gases' factors on the same row break a tie. None when no cell or no single best."""

        scored: list[tuple[int, Cell]] = []
        for cell in self._factor_cells(family):
            if not _same(cell.number or 0.0, value):
                continue
            header = classify(_header_above(self.grid, cell.sheet, cell.row, cell.column) + " factor")
            if header is None or header.gas != gas:
                continue
            row_numbers = [c.number for c in self.grid.row(cell.sheet, cell.row) if c.number is not None]
            score = 1 + sum(1 for v in siblings.values() if v is not None and any(_same(v, n) for n in row_numbers))
            scored.append((score, cell))
        if not scored:
            return None
        best = max(s for s, _ in scored)
        top = [c for s, c in scored if s == best]
        if len(top) != 1:
            return None
        return top[0], self._row_basis(top[0].sheet, top[0].row, family)

    # --- engagement-wide ---------------------------------------------------------------------------------------
    def engagement(self, located: Located) -> None:
        out = located.engagement
        self._gwps(out)
        self._ef_source(located, out)
        self._totals(out)

    def _gwps(self, out: LineLocated) -> None:
        for cell in self.grid.all_cells():
            if cell.number is not None or not _GWP_HEADING.search(norm(cell.text)) or len(cell.text) > 80:
                continue
            found: dict[str, Cell] = {}
            for row in range(cell.row, cell.row + 10):
                cells = self.grid.row(cell.sheet, row)
                label = next((c for c in cells if c.number is None and norm(c.text) in _GAS_NAME), None)
                if label is None:
                    continue
                value = next((c for c in cells if c.column > label.column and c.number is not None), None)
                if value is not None and _GAS_NAME[norm(label.text)] not in found:
                    found[_GAS_NAME[norm(label.text)]] = value
            co2 = found.get("CO2")
            if co2 is not None and co2.number == 1.0 and len(found) >= 2:
                for gas, value in found.items():
                    out.found[f"gwp.{gas}"] = _found(f"gwp.{gas}", value, "the GWP listed under a GWP heading",
                                                     unit="t CO2e/t")
                return

    def _ef_source(self, located: Located, out: LineLocated) -> None:
        factors = [f for line in located.lines.values() for k, f in line.found.items() if k.startswith("ef.")
                   and f.reason.startswith("the factor table")]
        candidates = [c for c in self.grid.all_cells() if c.number is None and _SOURCE_NAMES.search(c.text)]
        if not candidates:
            return
        rows = {(f.sheet, int(re.sub(r"[A-Z]+", "", f.cell))) for f in factors}
        sheets = {f.sheet for f in factors}
        same_row = [c for c in candidates if (c.sheet, c.row) in rows]
        same_sheet = [c for c in candidates if c.sheet in sheets]
        pick = (same_row or same_sheet or sorted(candidates, key=lambda c: len(c.text)))[0]
        others = [c for c in candidates if c.text == pick.text]
        reason = "the text naming the emission factor source" + ("" if same_row or same_sheet else EF_SOURCE_FAR)
        out.found["ef_source"] = _found("ef_source", pick, reason, unit=None, others=others)

    def _totals(self, out: LineLocated) -> None:
        hits: dict[str, list[_Copy]] = defaultdict(list)
        for sheet in self.grid.sheets:
            if sheet in self.r.skipped:
                continue
            for row in self.grid.rows(sheet):
                cells = self.grid.row(sheet, row)
                label = next((c for c in cells if c.number is None), None)
                if label is None or label.column > 3:
                    continue
                text = norm(label.text)
                prefix = "category.stationary" if _CATEGORY.match(text) else "scope1" if _SCOPE1.match(text) else None
                if prefix is None or any(self.r.facilities.match(c.text) for c in cells):
                    continue
                for cell in cells:
                    if cell.number is None or cell.column <= label.column:
                        continue
                    kind = classify(_header_above(self.grid, sheet, row, cell.column))
                    if kind is None:
                        continue
                    if kind.unit is None:
                        continue  # the header prints no unit: left out, never assumed
                    if kind.name in ("sum_co2e", "total", "co2e_total", "co2e_plain"):
                        hits[f"{prefix}.co2e"].append(_Copy(cell, kind))
                    elif kind.name == "mass" and kind.gas and prefix == "category.stationary":
                        hits[f"{prefix}.{kind.gas}"].append(_Copy(cell, kind))
        for value_id, copies in hits.items():
            picked, others, ambiguous = _pick(copies)
            if ambiguous:
                out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
            elif picked is not None and len({c.kind.unit for c in copies}) == 1:
                unit = picked.kind.unit
                out.found[value_id] = _found(value_id, picked.cell, "the row that names this total",
                                             unit=f"{unit} CO2e" if value_id.endswith("co2e") else unit, others=others)


_OTHER_TABLE = re.compile(r"\b(prior|previous|last year|comparison|comparative|comparatives|budget|budgeted|forecast|"
                          r"plan|planned|target|targets|baseline|base year)\b")
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_FIGURES = frozenset({"activity", "mass", "mass_share", "co2e", "sum_co2e", "total"})  # a line's own, never a factor table's


def side_by_side(grid: Grid, names: dict[str, str]) -> Grid:
    """The workbook with each of several tables that stand beside one another in a sheet as a sheet of its own (``names``:
    that sheet -> the real one). Their header row leaves a column empty between them down to the last row, and each has
    a title of its own or a column name the other has too. Cells keep the sheet they are in."""

    out = Grid(document_id=grid.document_id, unseen=grid.unseen, partial=grid.partial)
    for sheet in grid.sheets:
        rows = grid.rows(sheet)
        taken: set[int] = set()
        views: dict[str, dict[int, dict[int, Cell]]] = {}
        for n, header in enumerate(rows):
            cells = grid.row(sheet, header)
            if header in taken or len(cells) < 4 or not _is_header_row(cells):
                continue
            starts = [cells[0].column] + [b.column for a, b in zip(cells, cells[1:], strict=False) if b.column > a.column + 1]
            blocks = [[c for c in cells if lo <= c.column and (n2 + 1 == len(starts) or c.column < starts[n2 + 1])]
                      for n2, lo in enumerate(starts)]
            if len(blocks) < 2 or any(len(b) < 2 for b in blocks):
                continue
            gaps = {c for a, b in zip(blocks, blocks[1:], strict=False) for c in range(a[-1].column + 1, b[0].column)}
            end = n
            while end + 1 < len(rows) and rows[end + 1] - rows[end] <= 2 and not gaps & set(grid.cells[sheet][rows[end + 1]]):
                end += 1
            top = n
            while top and rows[top] - rows[top - 1] <= 2 and rows[top - 1] not in taken and all(
                    c.number is None and c.column in starts for c in grid.row(sheet, rows[top - 1])):
                top -= 1
            above = {c.column for r in rows[top:n] for c in grid.row(sheet, r)}
            shared = set.intersection(*({norm(c.text) for c in b} for b in blocks))
            if end == n or (end + 1 < len(rows) and rows[end + 1] - rows[end] <= 2) or not (shared or above >= set(starts)):
                continue
            for k, lo in enumerate(starts):
                view = f"{sheet}\x00{header}.{k}"
                names[view] = sheet
                own = views.setdefault(view, {})
                for r in rows[top:end + 1]:
                    kept = {c: cell for c, cell in grid.cells[sheet][r].items() if c >= lo and (
                        k + 1 == len(starts) or c < starts[k + 1])}
                    if r < header and not kept and lo not in above and set(grid.cells[sheet][r]) == {starts[0]}:
                        kept = {lo: grid.cells[sheet][r][starts[0]]}  # one title over both
                    if kept:
                        own[r] = kept
            taken |= set(rows[top:end + 1])
        out.sheets.append(sheet)
        out.cells[sheet] = {r: grid.cells[sheet][r] for r in rows if r not in taken}
        for view, body in views.items():
            out.sheets.append(view)
            out.cells[view] = body
    return out


def _sheet_label(grid: Grid, sheet: str) -> str:
    """A sheet's name and its title: a lone text at the top (a header row's column names are not a title)."""

    texts = []
    for r in grid.rows(sheet)[:3]:
        cells = grid.row(sheet, r)
        if len(cells) != 1 or cells[0].number is not None:
            break
        texts.append(cells[0].text)
    return norm(" ".join([sheet, *texts]))


def skipped_sheets(grid: Grid, year: int | None = None) -> set[str]:
    """Sheets whose lines are not this year's figures: a prior-year, comparison, budget, forecast, plan or target sheet,
    or one that names only years other than the reporting year (``year``; else the latest year the other sheets name).
    Factor and GWP tables are still read there (an edition year is not a reporting year)."""

    labels = {sheet: _sheet_label(grid, sheet) for sheet in grid.sheets}
    other = {sheet for sheet, label in labels.items() if _OTHER_TABLE.search(label)}
    named = {sheet: {int(y) for y in _YEAR.findall(label)} for sheet, label in labels.items()}
    if year is None:
        years = [y for sheet, ys in named.items() if sheet not in other for y in ys]
        year = max(years) if years else None
    if year is not None:
        other |= {sheet for sheet, ys in named.items() if ys and year not in ys}
    return other


# --- a company-wide line: strict, and empty wherever it is not plain -------------------------------------------------
_SITE_HEAD = re.compile(r"\b(?:facility|site|plant|location|building|branch|store|entity|depot)\b")
_EVERY_SITE = re.compile(r"\btotals?\b|^all (?:sites|facilities|locations|plants|buildings)\b|^(?:combined|overall|all|company[- ]wide)\b")
_WHOLE_COMPANY = re.compile(r"\b(?:company[- ]?wide|whole company|entire company|all (?:sites|facilities)|corporate total)\b")
_SUMMARY = re.compile(r"\b(?:summary|totals?|inventory|trend|by fuel|by source)\b")
# Words a heading, a title or a tab can be made of and name no place. Any other word may be one.
_NO_PLACE = frozenset("""a all and activity annual by calc calcs calculations carbon co co2 co2e combustion company consumption
    conversion conversions corporate cy data direct emission emissions energy factor factors for from fuel fuels fy gal gallons
    gas ghg greenhouse inc inventory kg llc log ltd of on period purchases quantity report reporting scope sheet source sources
    stationary summary tco2e the to total totals trend unit units usage use wide year january february march april may june
    july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec""".split())
_GENERIC_SITE = frozenset({"plant", "site", "facility"})
# rows of another scope are never a stationary line's
_OTHER_SCOPE = re.compile(r"\bscope\s*[23]\b|\bupstream\b|\bwell[- ]to[- ]tank\b|\bwtt\b")
_NEVER_USE = re.compile(r"\b(?:cost|price|paid|spend|usd|amount due|charges?|factor|ef|hhv|heat content|capacity|size|"
                        r"ownership|share|percent|rate|gwp|id|zip|phone|year|date|month|day)\b|[$%]|\bper (?:gal|therm|unit)|"
                        r"(?:\b(?:no|number)\.?|#)$")
_NEVER_EVEN_WITH_A_UNIT = re.compile(r"\b(?:cost|price|paid|amount(?! used)|factor|hhv|heat content|capacity|size)\b|[$]|"
                                     r"\bper (?:gal|therm|unit)|\bmultipl")
_GALLONS = re.compile(r"\bgal(?:lon)?s?\b")
_SCALED = re.compile(r"\b(?:thousand|million)\b|000s?\b")
_WRITTEN = re.compile(r"^\s*[~\u2248]?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:\(?est(?:\.|imated)?\)?|[a-z]{1,10}\.?)?\s*$", re.I)
_CO2E_NAMES = frozenset({"co2e", "sum_co2e", "co2e_total", "co2e_plain"})
# a CO2e figure's unit as it is written, and how many tonnes one of it is
_MASSES = ((re.compile(r"\bkg"), "kg CO2e", 0.001), (re.compile(r"\b(?:lbs?|pounds?)\b"), "lb CO2e", 0.00045359237),
           (re.compile(r"\bshort\b|\blong\b"), None, 0.0),
           (re.compile(r"\b(?:t|mt|tonnes?|metric tons?)\b|\bm?tco2"), "t CO2e", 1.0))


@dataclass(frozen=True)
class _Amount:
    """One figure of the line's fuel, wherever the workbook has it."""

    sheet: str
    table: tuple[str, int | None]  # (view, header row)
    place: tuple[str, int]  # (sheet, row)
    cell: Cell
    measure: str  # "activity", "converted" or "co2e"
    unit: str | None  # None: cannot be read
    value: float  # a CO2e figure in tonnes
    site: str | None  # the site its row, table or tab names
    total: bool  # a total's or a subtotal's row
    company: bool  # its row or its block is labelled as the whole company
    headed: bool  # a title is the company's name
    placed: bool  # a title or the tab may name a place
    summary: bool


def _could_be_place(text: str, known: Collection[str]) -> bool:
    return any(len(t) > 1 and not any(c.isdigit() for c in t) and t not in _NO_PLACE and t not in known
               and fuel_family(t) is None for t in tokens(text))


def _is_facility(written: str, facility: str) -> bool:
    """The same name, or one is the other's leading words with only "Plant", "Site" or "Facility" left over."""

    one, other = sorted((tokens(written), tokens(facility)), key=len)
    return bool(one) and not set(one) <= _GENERIC_SITE and other[: len(one)] == one and set(other[len(one):]) <= _GENERIC_SITE


def _names_site(title: str, facility: str) -> bool:
    words, name = tokens(title), tokens(facility)
    return _is_facility(title, facility) or (bool(name) and words[: len(name)] == name
                                             and not any(c.isdigit() and len(t) < 4 for t in words[len(name):] for c in t)
                                             and not _could_be_place(" ".join(words[len(name):]), ()))


def _mass(texts: Iterable[str]) -> tuple[str | None, float]:
    for text in texts:
        for pattern, unit, tonnes in _MASSES:
            if pattern.search(norm(text)):
                return unit, tonnes
    return None, 0.0


def _nearest_header(reader: _Reader, view: str, row: int) -> int | None:
    """The nearest header row above, however far."""

    return next((r for r in reversed(reader.grid.rows(view)) if r < row and _is_header_row(cells := reader.grid.row(view, r))
                 and not any(reader.facilities.match(c.text) for c in cells)), None)


def _amounts(reader: _Reader, line: LineRef, client: str, facility: str | None) -> list[_Amount]:
    """Every quantity and CO2e figure of the line's fuel, on the tables that are read, vehicles and other scopes aside.
    The fuel is the one the row, the column, the title or the tab names: a figure nothing names is no part of this."""

    out: list[_Amount] = []
    known = set(tokens(client))
    own_name = norm(client).strip(" .")
    namesakes: list[int] = []  # figures whose site cell is the company's own name
    for view in reader.grid.sheets:
        sheet = reader.name(view)
        if sheet in reader.skipped:
            continue
        carried: tuple[int, int | None, str] | None = None  # the last row that names a site: (row, header, name)
        for row in reader.grid.rows(view):
            cells = reader.grid.row(view, row)
            if reader.topic(sheet, row) == about.VEHICLES:
                continue
            header = _nearest_header(reader, view, row)
            heads, kinds = reader._kinds(view, header) if header is not None else ({}, {})  # noqa: SLF001
            labels = [c for c in cells if c.number is None]
            texts = [norm(c.text) for c in labels]
            titles = [c.text for c in reader.titles(view, header if header is not None else row)]
            above = [norm(t) for t in [*titles, sheet]]
            site_columns = {c for c, h in heads.items() if (_SITE_HEAD.search(norm(h.split("|")[-1]))
                            and kinds.get(c) is None) or ((k := kinds.get(c)) is not None and k.name == "facility")}
            site = next((c.text for c in labels if c.column in site_columns), None)
            subtotal = any(_SUBTOTAL.search(t) for t in texts)
            total = subtotal or any(_TOTAL_ROW.search(t) for t in texts)
            if site is None and carried is not None and carried[:2] == (row - 1, header) and not total:
                site = carried[2]
            if site is not None:
                carried = (row, header, site)
            company = any(_WHOLE_COMPANY.search(t) or (own_name and t.strip(" .") == own_name) for t in texts) \
                or any(_WHOLE_COMPANY.search(norm(t)) for t in titles)
            headed = bool(own_name) and any(norm(t).strip(" .") == own_name for t in titles)
            namesake = site is not None and norm(site).strip(" .") == own_name and not total \
                and not any(_WHOLE_COMPANY.search(t) for t in [*texts, *(norm(t) for t in titles)])
            if site is not None and (_EVERY_SITE.search(norm(site)) or _SUBTOTAL.search(norm(site)) or company):
                site = None
            if site is None and facility and not company and any(_names_site(t, facility) for t in [*titles, sheet]):
                site = facility  # a tab or a title that names the one facility
            if site is None and subtotal:
                continue  # part of what is counted already
            if any(_OTHER_SCOPE.search(t) for t in texts) or any(
                    _OTHER_SCOPE.search(t) and not re.search(r"\bscope\s*1\b", t) for t in above):
                continue
            named = {f for t in texts if (f := fuel_family(t) or _fuel_in(t))}
            of_table = {f for t in [*titles, sheet] if (f := _fuel_in(t))}
            if not named and not of_table and total and header is not None:  # "Grand total": of the table's one fuel
                of_table = {f for r in reader.grid.rows(view) if header < r < row for c in reader.grid.row(view, r)
                            if c.number is None and (f := fuel_family(c.text))}
                of_table = of_table if len(of_table) == 1 else set()
            unit_cell = next((c for c in labels if (k := kinds.get(c.column)) is not None and k.name == "unit"
                              or norm(heads.get(c.column, "").split("|")[-1]) in ("unit", "units", "uom")), None)
            for cell in cells:
                head = heads.get(cell.column, "")
                kind = kinds.get(cell.column) if header is not None else classify(" | ".join(texts)) if texts else None
                value = cell.number
                if value is None:  # "~600", "600 gal": somebody's amount all the same
                    written = _WRITTEN.match(cell.text) if cell is not unit_cell else None
                    if written is None:
                        continue
                    value = float(written[1].replace(",", ""))
                fuels = named or {f for f in [_fuel_in(head)] if f} or of_table
                if not value or line.family not in fuels or _OTHER_SCOPE.search(norm(head)) \
                        or _OTHER_TABLE.search(norm(head)):
                    continue
                years = {int(y) for y in _YEAR.findall(norm(head))}
                if reader.year and years and reader.year not in years:
                    continue
                if reader.year and any((y := _YEAR_ONLY.match(norm(c.text))) and int(y[1]) != reader.year for c in cells
                                       if _YEAR_HEAD.search(norm(heads.get(c.column, "")))):
                    continue
                written_unit = unit_cell.text if unit_cell is not None else ""
                if "/" in written_unit or " per " in norm(written_unit):
                    continue  # a factor's row
                if (kind is not None and kind.name in _CO2E_NAMES and not (kind.name == "co2e" and kind.gas)) or (
                        _CO2E.search(norm(head)) and (kind is None or kind.name == "activity")):
                    measure = "co2e"
                    unit, tonnes = _mass([head, written_unit])
                    value *= tonnes
                else:
                    unit = (_canonical(written_unit) if written_unit else None) or (
                        kind.measure if kind is not None else None) or _canonical(head) or (
                        "gal" if _GALLONS.search(norm(head)) else None)
                    worded = _GALLONS.search(norm(head)) and line.unit == "gal"  # "Gallons by delivery date"
                    quantity = kind is not None and kind.name in ("activity", "converted")
                    if kind is not None and kind.name not in ("activity", "annual", "month", "converted") and not worded:
                        continue
                    if not quantity and (_NEVER_EVEN_WITH_A_UNIT.search(norm(head)) or (
                            kind is None and _NEVER_USE.search(norm(head)) and not _GALLONS.search(norm(head)))):
                        continue
                    measure = "converted" if kind is not None and kind.name == "converted" else "activity"
                if any(_SCALED.search(norm(t)) for t in (head, written_unit, *titles)):
                    unit = None  # "thousand gal": not read
                if namesake:
                    namesakes.append(len(out))
                out.append(_Amount(
                    sheet, (view, header), (sheet, row), cell, measure, unit, value, site and norm(site), total, company,
                    headed, any(_could_be_place(t, known) for t in [*titles, sheet]), any(_SUMMARY.search(t) for t in above)))
    if any(a.site for a in out):  # beside other sites, the company's own name is one more of them
        for n in namesakes:
            out[n] = replace(out[n], site=own_name, company=False)
    # a total under the rows of one site is that site's
    for n, a in enumerate(out):
        if a.total and a.site is None and not a.company:
            sites = {b.site for b in out if b.table == a.table and not b.total and b.site}
            if len(sites) == 1 and not any(b.table == a.table and not b.total and not b.site for b in out):
                out[n] = replace(a, site=next(iter(sites)))
    return out


def _sum_of(whole: _Amount, parts: list[_Amount]) -> bool:
    """``whole`` is the sum of ``parts``, to the digits printed."""

    def half(a: _Amount) -> float:
        return 0.5 * _digit(a.cell) * (a.value / a.cell.number) if a.cell.number else 0.0

    off = abs(whole.value - math.fsum(p.value for p in parts))
    return bool(parts) and off <= half(whole) + sum(half(p) for p in parts) + 1e-9 * abs(whole.value)


def _site_parts(amounts: list[_Amount]) -> list[_Amount] | None:
    """The figures that name a site, each counted once: a summary that repeats a site's own is left out. None: a summary
    says something else for a site."""

    records = [a for a in amounts if a.site and not a.total]
    parts = [a for a in records if not a.summary]
    repeats: dict[tuple[tuple[str, int | None], str, str], list[_Amount]] = defaultdict(list)
    for a in records:
        if a.summary and a.site:
            repeats[(a.table, a.site, a.measure)].append(a)
    detail = {(a.site, a.measure) for a in parts}
    for (_table, site, measure), again in repeats.items():
        if (site, measure) not in detail:
            parts += again
            continue
        have = [a for a in records if not a.summary and a.site == site and a.measure == measure]
        if not _sum_of(replace(again[0], value=math.fsum(a.value for a in again)), have):
            return None
    return parts


def _hidden_fuel(grid: Grid, family: str | None) -> bool:
    """A sheet that is not shown has the line's fuel and a number: it may be another site."""

    sheets: dict[str, list[str]] = defaultdict(list)
    for name, text in zip(grid.unseen[::2], grid.unseen[1::2], strict=False):
        sheets[name].append(text)
    return any(any(number_of(t) is not None or _WRITTEN.match(t) for t in texts)
               and any((fuel_family(t) or _fuel_in(norm(t))) == family for t in [name, *texts])
               for name, texts in sheets.items())


@dataclass(frozen=True)
class _Ruling:
    site: str | None  # the one site whose figures are the company's
    printed: list[_Amount]  # else the company's own row
    others: set[tuple[str, int]]  # the rows that are not the line's
    figures: Mapping[str, list[_Amount]]  # the site's, by measure


def _company_line(reader: _Reader, line: LineRef, client: str, facilities: Sequence[str] | None,
                  totals_said: Sequence[tuple[float, list[str]]]) -> _Ruling | None:
    """What a company-wide line may take from a workbook that names sites. None: the workbook names no site for this
    fuel, and is read as it always was."""

    only = facilities[0] if facilities is not None and len(facilities) == 1 else None
    amounts = _amounts(reader, line, client, only)
    sites = {a.site for a in amounts if a.site}
    if not sites:
        return None
    every = {a.place for a in amounts}
    nothing = _Ruling(None, [], every, {})
    if _hidden_fuel(reader.grid, line.family):
        return nothing
    own = [a for a in amounts if a.site]
    rest = [a for a in amounts if not a.site]
    records = {m: [a for a in own if a.measure == m and not a.total] for m in ("activity", "converted", "co2e")}
    figures = {m: records[m] or [a for a in own if a.measure == m][:1] for m in records}
    unit_of = {"activity": line.unit, "co2e": None}

    def readable(a: _Amount) -> bool:
        return a.unit is not None and (a.measure != "activity" or not line.unit or a.unit == line.unit)

    def companys(a: _Amount) -> bool:
        """The row is labelled as the company's (a title with its name says so only over two or more sites), or it is the
        total of one table of two or more sites."""

        if not readable(a) or a.placed:
            return False
        if a.company or (a.headed and len(sites) > 1):
            return True
        parts = [b for b in own if b.table == a.table and b.measure == a.measure and not b.total
                 and b.cell.column == a.cell.column and b.unit == a.unit]
        return a.total and len({b.site for b in parts}) > 1 and _sum_of(a, parts)

    printed = [a for a in rest if a.measure in unit_of and companys(a)]
    main = [a for a in printed if not a.summary]  # a summary's repeat of the same figure is not a second row
    printed = main + [a for a in printed if a.summary and not any(b.measure == a.measure and _sum_of(a, [b]) for b in main)]
    if printed:
        if len({a.place for a in printed}) > 1 or len({a.measure for a in printed}) != len(printed):
            return nothing  # two company rows: which is it?
        parts_of = _site_parts(amounts)
        if parts_of is None or not all(readable(a) for a in parts_of):
            return nothing
        by_measure = {m: [a for a in parts_of if a.measure == m] for m in records}
        # it has to be the sum of every site's rows, and nothing else of the fuel may be unexplained
        if not all({b.site for b in by_measure[a.measure]} == sites and _sum_of(a, by_measure[a.measure])
                   for a in printed):
            return nothing
        places = {a.place for a in printed}
        for a in rest:
            if a.place not in places and not ((a.total or a.summary) and not a.placed
                                              and _sum_of(a, by_measure[a.measure])):
                return nothing
        return _Ruling(None, printed, every, {})
    if len(sites) != 1 or not all(readable(a) for a in amounts):
        return nothing
    site = next(iter(sites))
    for a in own:  # the site's own total that is not what its rows add up to
        if a.total and records[a.measure] and a.place not in {r.place for r in records[a.measure]} \
                and not _sum_of(a, records[a.measure]) and not any(_SUBTOTAL.search(norm(c.text))
                                                                   for c in reader.grid.row(a.table[0], a.place[1])):
            return nothing
    for a in rest:  # anything else of the fuel has to be a plain repeat of the site's own
        if not ((a.total or a.summary) and not a.placed and _sum_of(a, figures[a.measure])):
            return nothing
    tonnes = math.fsum(a.value for a in figures["co2e"])
    # a stationary or Scope 1 total that is just this site's emissions: no other site has any of the fuel
    about_none = {*tokens(client), *tokens(site)}
    agreed = bool(figures["co2e"]) and any(abs(said - tonnes) <= max(0.005, 1e-4 * said) and not any(
        _could_be_place(text, about_none) or set(tokens(site)) <= set(tokens(text)) for text in where)
        for said, where in totals_said)
    if not (agreed or (only is not None and _is_facility(site, only))):
        return nothing
    written = next((c.text for view in reader.grid.sheets for r in reader.grid.rows(view)
                    for c in reader.grid.row(view, r) if norm(c.text) == site), only or site)
    return _Ruling(written, [], {a.place for a in rest}, figures)


def _headings(reader: _Reader, found: Found) -> list[str]:
    """The titles and the tab a figure stands under."""

    row = int(re.sub(r"[^0-9]", "", found.cell))
    view = next((v for v in reader.views_of.get(found.sheet, [found.sheet])
                 if any(c.ref == found.cell for c in reader.grid.row(v, row))), found.sheet)
    header = _nearest_header(reader, view, row)
    return [*(c.text for c in reader.titles(view, header if header is not None else row)), found.sheet]


def _strays(found: Mapping[str, Found], figures: Mapping[str, list[_Amount]]) -> bool:
    """A quantity or a CO2e figure read for the site that is not what the site's own rows say."""

    for value_id, measure in (("activity.total", "activity"), ("sum_co2e", "co2e")):
        if (got := found.get(value_id)) is None:
            continue
        tonnes = _mass([got.unit or ""])[1] if measure == "co2e" else 1.0
        parts = figures.get(measure) or []
        whole = math.fsum(p.value for p in parts)
        room = 0.005 if measure == "co2e" else 0.5 + 1e-9 * abs(whole)
        if not parts or not isinstance(got.value, float | int) or abs(float(got.value) * tonnes - whole) > room:
            return True
    return False


def locate(grid: Grid, lines: Sequence[LineRef], year: int | None = None, reporting: periods.Span | None = None,
           client: str = "", facilities: Sequence[str] | None = None) -> Located:
    """Every company value the rules can place, per line and engagement-wide. Nothing is guessed. ``year``: the
    engagement's reporting year, when known. ``reporting``: its reporting period, for a record's month without a year.
    ``client``: the company's name, which says nothing about a table it heads. ``facilities``: the names on the
    engagement's facility list (None: not known).

    A figure that names a site is that site's. Where nothing is read in the company's own name for a company-wide line,
    and the workbook names sites, the line takes only: one row the company prints for itself (labelled so, or the total of
    a table of two or more sites); or else the one site's figures, where the facility list is that site or a stationary or
    Scope 1 total is just its emissions, and nothing else of the fuel is unexplained. Otherwise it is empty, for
    Sustentra's AI too."""

    located, reader = _locate(grid, lines, year, reporting, client)
    said = [(float(found.value) * _mass([found.unit or ""])[1], _headings(reader, found)) for key in
            ("category.stationary.co2e", "scope1.co2e") if (found := located.engagement.found.get(key)) is not None
            and isinstance(found.value, float | int)]
    for line in lines:
        if not line.key.endswith(":company") or any(o.key != line.key and o.family == line.family for o in lines) \
                or any(k != "identity" and k.split(".")[0] in _FIGURES for k in located.line(line.key).found):
            continue
        ruled = _company_line(reader, line, client, facilities, said)
        if ruled is None:
            continue
        if ruled.site is not None:  # read again with its name, for this line only: the others keep their own
            named = replace(line, names=(*line.names, ruled.site))
            again, _reader = _locate(grid, [named if o.key == line.key else o for o in lines], year, reporting, client)
            if not _strays(again.line(line.key).found, ruled.figures):
                located.lines[line.key] = again.lines[line.key]
                located.refuses = _refusing(located.refuses, _either(again.refuses, _on_rows(ruled.others)), line.key)
                continue
        totals = {}
        for a in ruled.printed:
            value_id = "sum_co2e" if a.measure == "co2e" else "activity.total"
            totals[value_id] = _found(value_id, a.cell, "the row that names this total", unit=a.unit)
        located.lines[line.key] = LineLocated(found=totals)
        located.refuses = _refusing(located.refuses, lambda *_: True, line.key)
    return located


def _either(one: Callable[[str, str, str, int], bool], other: Callable[[str, str, str, int], bool]
            ) -> Callable[[str, str, str, int], bool]:
    return lambda *at: one(*at) or other(*at)


def _refusing(before: Callable[[str, str, str, int], bool], mine: Callable[[str, str, str, int], bool],
              key: str) -> Callable[[str, str, str, int], bool]:
    return lambda k, v, sheet, row: (mine if k == key else before)(k, v, sheet, row)


def _on_rows(places: set[tuple[str, int]]) -> Callable[[str, str, str, int], bool]:
    return lambda _key, _value, sheet, row: (sheet, row) in places


def _locate(grid: Grid, lines: Sequence[LineRef], year: int | None, reporting: periods.Span | None,
            client: str) -> tuple[Located, _Reader]:
    reader = _Reader(grid, lines, client)
    reader.year = year
    reader.skipped = skipped_sheets(grid, year)
    views = [v for v in reader.grid.sheets if reader.name(v) not in reader.skipped]
    for sheet in views:
        reader.row_lines(sheet)
    for sheet in views:
        reader.column_lines(sheet)
    for sheet in views:
        reader.titled_lines(sheet)
    decider = _Decider(reader, grid, reporting)
    keyed = {line.key: line for line in lines}

    def refuses(line_key: str, value_id: str, sheet: str, row: int) -> bool:
        line = keyed.get(line_key)
        return line is not None and reader.refuses(line, value_id, sheet, row)

    def lower_at(sheet: str, ref: str) -> bool:
        place = parse_a1(ref)
        cell = grid.get(sheet, *place) if place else None
        if cell is None:
            return True  # not there to be read: not confirmed as a higher one
        header = _header_above(grid, sheet, cell.row, cell.column)
        texts = [c.text for c in grid.row(sheet, cell.row) if c.number is None]
        if any(_says_lower(t) for t in [header, *texts]):
            return True
        if _says_higher(header) or any(says_higher_basis(t) for t in texts):
            return False
        kind = classify(f"{header} | {' | '.join(texts)}")
        return (kind is not None and kind.lower) or grid.mentions_lower()

    located = Located(refuses=refuses, lower_at=lower_at)
    vehicles = {f"{sheet}!{row}" for sheet in grid.sheets for row in grid.rows(sheet)
                if reader.topic(sheet, row) == about.VEHICLES}
    for line in lines:
        out = located.line(line.key)
        out.refused |= vehicles
        got = reader.collected.get(line.key)
        if got is not None:
            decider.line(line, got, out)
    decider.engagement(located)
    return located, reader
