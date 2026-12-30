"""The rules that locate company values in a workbook, whatever its layout (``docs/company-column.md`` section 2).

No layout is assumed. A calculation line is found where a facility and a fuel are named together:

* **a row**: one cell names the facility (its Setup id, name, or a word of the name no other facility has) and one
  starts with the fuel; the values are the row's other cells, each named by its column header;
* **a column**: a header row names facilities (a blank cell takes the merged cell on its left) and a row just below
  names the fuels; the values are the column's cells, each named by its row label, unit column and the section
  heading above it ("Emissions, 100%" / "CO2" / "t").

* **a titled table**: the title above a table (or the sheet's name) names the facility and the fuel, and its rows are
  records and a "Total" row: a tab per fuel or per site.

A table, section or row about vehicles ("Fleet", "Company vehicles", "Mobile combustion") is never read for these lines: a
fleet's diesel is not the diesel burned in stationary equipment.

A table with a period (Quarter, Month, a month-named sheet) or with several rows for one line holds **records**; a
table with one row per line holds the line's **totals**. Factors are traced to the factor table they were copied from
(same fuel, same number, the other gases' factors on the same row); GWPs to the rows under a GWP heading (CO2 must be
1); category and Scope 1 totals to rows that name them. Two cells that both fit with different numbers are never
added or chosen between: the value is left out and listed as ambiguous. Pure: no I/O, nothing guessed.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from backend.app.domain import fuel_units
from backend.app.services.company_column import periods
from backend.app.services.company_column.grid import Cell, Grid
from backend.app.services.company_column.values import GASES, Found, LineLocated, Located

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

_TOTAL_ROW = re.compile(r"\btotals?\b")
# What a table, a section or a row is about. Stationary equipment named beside vehicles decides for the equipment.
_VEHICLES = re.compile(r"\b(?:vehicles?|fleets?|on-road|trucks?|cars?|automobiles?|fuel cards?|"
                       r"mobile (?:combustion|sources?|emissions?|fuels?))\b|^(?:scope 1 )?mobile$")
_EQUIPMENT = re.compile(r"\b(?:stationary|boilers?|generators?|heating|heaters?|furnaces?|buildings?|facilit(?:y|ies))\b")
_NOT_A_RECORD = re.compile(r"\b(?:sub ?-?totals?|averages?|avg|mean|change|changes|variance|difference|yoy|ytd)\b")
_YEAR_ONLY = re.compile(r"^(?:fy|cy|year|fiscal year|calendar year)? ?(20\d{2})(?:\.0)?$")
_YEAR_HEAD = re.compile(r"^(?:reporting |fiscal |calendar )?year$")
_CONVERSION = re.compile(r"^(.{1,30}?) (?:to|into|->) (.{1,30})$")


# --- text -------------------------------------------------------------------------------------------------------
def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate({0x2082: "2", 0x2084: "4"})
    return " ".join(text.casefold().replace("–", "-").replace("—", "-").split())


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", norm(text))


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
        self.distinct = {f: {t for t in ws if not any(t in other for g, other in words.items() if g != f)}
                         for f, ws in words.items()}

    def match(self, text: str) -> str | None:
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
    role: str | None = None  # a period column's: "start", "end", "month"
    measure: str | None = None  # the activity unit its own header prints ("Gallons", "Quantity (gal)"), canonical


# Units of energy a heat content's header prints. "MBtu" is a thousand Btu or a million: shown as printed, never converted.
_ENERGY_WORD = re.compile(r"(?<![a-z0-9])(mmbtus?|mm btus?|million btus?|kbtus?|thousand btus?|mbtus?|btus?|therms?|"
                          r"dekatherms?|dth|gj|mj|mwh|kwh)(?![a-z0-9])")
_ENERGY_NAME = {"mmbtu": "MMBtu", "mm btu": "MMBtu", "million btu": "MMBtu", "kbtu": "kBtu", "thousand btu": "kBtu",
                "mbtu": "MBtu", "btu": "Btu", "therm": "therm", "dekatherm": "Dth", "dth": "Dth", "gj": "GJ", "mj": "MJ",
                "mwh": "MWh", "kwh": "kWh"}
_LOWER = re.compile(r"\b(?:lhv|ncv|lower heat\w*|lower calorific|net heat\w*|net calorific|net cv)\b")
_PER = re.compile(r"(?:\bper\s+|/\s*)((?:short|metric|long) tons?|(?:standard )?cubic (?:feet|foot|meters?|metres?)|cu\.? ft|"
                  r"us gal(?:lons?)?|\d[\d,.^]*|[a-z][a-z0-9]*)")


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
            re.search(r"\b(mm)?btu per\b", text):
        energy = _energy(text)
        return Kind("heat", per=_heat_per(text, energy), energy=energy,
                    lower=is_lower_heating(text) or "net" in words)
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


class _Reader:
    def __init__(self, grid: Grid, lines: Sequence[LineRef]) -> None:
        self.grid = grid
        self.lines = list(lines)
        self.facilities = Facilities(lines)
        self.by: dict[tuple[str, str], list[LineRef]] = defaultdict(list)
        for line in lines:
            if line.family:
                self.by[(line.facility, line.family)].append(line)
        self.collected: dict[str, _Collected] = defaultdict(_Collected)
        self.line_cells: set[tuple[str, int]] = set()  # rows that are a calculation line (never a factor table)
        self.month_heads: dict[tuple[str, int, int], str] = {}  # (sheet, header row, column) -> its own text
        self._vehicles: dict[tuple[str, int], bool] = {}
        self.year: int | None = None  # the reporting year, when known
        self.skipped: set[str] = set()  # sheets of another year, a comparison, budget or plan: no line is read there

    def line_of(self, facility: str | None, family: str | None) -> LineRef | None:
        found = self.by.get((facility or "", family or ""), [])
        return found[0] if len(found) == 1 else None

    # --- what a row is about ----------------------------------------------------------------------------------
    def _about(self, texts: Iterable[str]) -> str | None:
        """"vehicles" or "equipment", as short texts say; a facility's own name ("Truck Depot") says neither."""

        said: set[str] = set()
        for text in texts:
            clean = norm(text)
            for name in sorted(self.facilities.exact, key=len, reverse=True):
                clean = re.sub(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", " ", clean)
            clean = " ".join(clean.split())
            said |= {"equipment"} if _EQUIPMENT.search(clean) else {"vehicles"} if _VEHICLES.search(clean) else set()
        return "equipment" if "equipment" in said else next(iter(said), None)

    def titles(self, sheet: str, header: int) -> list[Cell]:
        """The lone texts just above a header row, nearest first: a table's title and its notes."""

        out: list[Cell] = []
        for r in [r for r in reversed(self.grid.rows(sheet)) if r < header]:
            cells = self.grid.row(sheet, r)
            if _is_header_row(cells) and not out and r == header - 1:
                continue  # a header of two rows
            if len(cells) != 1 or cells[0].number is not None or len(out) == 5:
                break
            out.append(cells[0])
        return out

    def vehicles(self, sheet: str, row: int) -> bool:
        """The row is about vehicles: its own labels say so, else the section it is under, its table's title, its sheet."""

        key = (sheet, row)
        if key not in self._vehicles:
            header = self._header_row(sheet, row)
            section = next((c for r in range(row - 1, header or row, -1) for c in self.grid.row(sheet, r)[:1]
                            if c.number is None and len(self.grid.row(sheet, r)) == 1), None)
            own = [c.text for c in self.grid.row(sheet, row) if c.number is None and len(c.text) <= MAX_LABEL_CHARS]
            titles = [c.text for c in reversed(self.titles(sheet, header or row))]  # the title itself, then its notes
            levels = [own, [section.text] if section else [], titles[:1], titles[1:], [sheet]]
            self._vehicles[key] = next((s for level in levels if (s := self._about(level))), None) == "vehicles"
        return self._vehicles[key]

    # --- rows -----------------------------------------------------------------------------------------------
    def row_lines(self, sheet: str) -> None:
        blocks: dict[int, list[tuple[int, LineRef, Cell, Cell]]] = defaultdict(list)
        for row in self.grid.rows(sheet):
            cells = self.grid.row(sheet, row)
            facilities = [(c, f) for c in cells if c.number is None and (f := self.facilities.match(c.text))]
            fuels = [(c, f) for c in cells if c.number is None and (f := fuel_family(c.text))]
            if facilities:
                self.line_cells.add((sheet, row))
            if len({f for _, f in facilities}) != 1 or len({f for _, f in fuels}) != 1:
                continue
            line = self.line_of(facilities[0][1], fuels[0][1])
            header = self._header_row(sheet, row)
            if line is None or header is None or self.vehicles(sheet, row):
                continue
            blocks[header].append((row, line, facilities[0][0], fuels[0][0]))
        for header, rows in blocks.items():
            heads, kinds = self._kinds(sheet, header)
            counts: dict[str, int] = defaultdict(int)
            for _, line, _, _ in rows:
                counts[line.key] += 1
            records = any(n > 1 for n in counts.values()) or any(k is not None and k.name == "period"
                                                                 for k in kinds.values()) \
                or _MONTH.match(norm(sheet)) is not None
            signature = tuple(norm(heads[c]) for c in sorted(heads))
            for row, line, fac, fuel in rows:
                self._take_row(sheet, row, line, fac, fuel, kinds, records, signature, (sheet, header, "row"))

    def _kinds(self, sheet: str, header: int) -> tuple[dict[int, str], dict[int, Kind | None]]:
        """A header row's text and what it names, per column."""

        heads = self._heads(sheet, header)
        kinds = {col: classify(text) for col, text in heads.items()}
        self.month_heads = {(sheet, header, col): text.split("|")[-1].strip() for col, text in heads.items()}
        months = any(k is not None and k.name == "month" for k in kinds.values())
        return heads, {col: (Kind("activity") if k is not None and k.name == "annual" and months else
                             None if k is not None and k.name == "annual" else k) for col, k in kinds.items()}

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
            last, rest = self._total_and_records(sheet, body, heads, kinds)
            records = bool(last) or len(rest) > 1 or "period" in named
            signature = tuple(norm(heads[c]) for c in sorted(heads))
            self.line_cells |= {(sheet, row) for row in body}
            if records and rest:
                self.collected[line.key].titled.add((sheet, header))
            for row in sorted(last + rest):
                self._take_row(sheet, row, line, fac, fuel, kinds, records and row not in last, signature,
                               (sheet, header, "title"))

    def _total_and_records(self, sheet: str, body: list[int], heads: Mapping[int, str],
                           kinds: Mapping[int, Kind | None]) -> tuple[list[int], list[int]]:
        """A titled table's "Total" rows, and the rows that are its records: never a subtotal, an average, a comparison, a
        row of another year, or one that leaves out the label or period the others have."""

        last: list[int] = []
        rest: list[tuple[int, bool, bool]] = []
        year_columns = {c for c, text in heads.items() if _YEAR_HEAD.search(norm(text))}
        for row in body:
            cells = self.grid.row(sheet, row)
            label = norm(" ".join(c.text for c in cells if c.number is None))
            periods_of = [c for c in cells if c.column in year_columns or (
                (k := kinds.get(c.column)) is not None and k.name == "period")]
            years = {int(y[1]) for c in periods_of if (y := _YEAR_ONLY.match(norm(c.text)))}
            if _NOT_A_RECORD.search(label) or _OTHER_TABLE.search(label) or (years and self.year and self.year not in years):
                continue
            if _TOTAL_ROW.search(norm(next((c.text for c in cells if c.number is None), ""))):
                last.append(row)
            else:
                rest.append((row, bool(label), bool(periods_of)))
        labelled, dated = any(t for _, t, _ in rest) or bool(last), any(p for _, _, p in rest)
        return last, [r for r, t, p in rest if (p or not dated) and (t or p or not labelled)]

    def _title_line(self, sheet: str, header: int) -> tuple[LineRef, Cell, Cell] | None:
        """The line a table's title names, and the cells that name its facility and its fuel. One of each, or none; the
        sheet's name fills in what no title says."""

        titles = [c for c in self.titles(sheet, header) if len(c.text) <= MAX_LABEL_CHARS]
        tab = Cell(sheet, titles[-1].row, titles[-1].column, sheet, None) if titles else None
        facilities = [(c, f) for c in titles if (f := self.facilities.match(c.text))]
        fuels = [(c, f) for c in titles if (f := _fuel_in(c.text))]
        if tab is not None:
            facilities = facilities or [(titles[-1], f) for f in [self.facilities.match(tab.text)] if f]
            fuels = fuels or [(titles[-1], f) for f in [_fuel_in(tab.text)] if f]
        if len({f for _, f in facilities}) != 1 or len({f for _, f in fuels}) != 1:
            return None
        line = self.line_of(facilities[0][1], fuels[0][1])
        return (line, facilities[0][0], fuels[0][0]) if line is not None else None

    def _body(self, sheet: str, header: int, line: LineRef) -> list[int]:
        """The table's rows with numbers. None when a row names another facility or fuel, or names the line itself (then
        the rows say what they are, ``row_lines``)."""

        out: list[int] = []
        before = header
        for row in [r for r in self.grid.rows(sheet) if r > header]:
            cells = self.grid.row(sheet, row)
            if row - before > 2 or (len(cells) >= 3 and _is_header_row(cells)):
                break
            before = row
            labels = [c.text for c in cells if c.number is None]
            facilities = {f for t in labels if (f := self.facilities.match(t))}
            fuels = {f for t in labels if (f := fuel_family(t))}
            if facilities - {line.facility} or fuels - {line.family} or (facilities and fuels):
                return []
            if any(c.number is not None for c in cells):
                if self.vehicles(sheet, row):
                    return []
                out.append(row)
        return out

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
        for r in range(row - 1, max(0, row - 40), -1):
            cells = self.grid.row(sheet, r)
            if not cells:
                continue
            if _is_header_row(cells) and not any(self.facilities.match(c.text) for c in cells):
                return r
        return None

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
        for gas in GASES:  # a factor whose unit has a column of its own
            of = next((c.cell.text for c in copies if c.kind.name == "ef_unit" and c.kind.gas == gas), None)
            stated = classify(f"{of} factor") if of else None
            if stated is not None and stated.name == "ef" and stated.gas == gas:
                copies = [replace(c, kind=replace(c.kind, numerator=c.kind.numerator or stated.numerator,
                                                  per=c.kind.per or stated.per))
                          if c.kind.name == "ef" and c.kind.gas == gas else c for c in copies]
        if any(c.number is None and is_lower_heating(c.text) for c in cells.values()):  # the row says so beside the number
            copies = [replace(c, kind=replace(c.kind, lower=True)) if c.kind.name in ("heat", "ef", "converted") else c
                      for c in copies]
        if unit_cell is not None and got.unit_text is None:
            got.unit_text = unit_cell.text
        elif printed is not None and got.unit_text is None:
            got.unit_text = printed
        if records:
            if got.records_source is None:
                got.records_source = signature
            if got.records_source != signature:
                return
            if not any(c.kind.name == "period" for c in copies) and _MONTH.match(norm(sheet)):
                copies = [replace(c, period=(sheet, None)) if c.kind.name == "activity" else c for c in copies]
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
                                                                         None))] for c in months)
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

    def _take_columns(self, sheet: str, head_row: int, fuel_row: int,
                      columns: dict[int, tuple[LineRef, Cell, Cell]]) -> None:
        first = min(columns)
        section = ""
        blank = 0
        for row in [r for r in self.grid.rows(sheet) if r > fuel_row]:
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

    text = copy.cell.text.strip().casefold()
    mantissa, _, power = text.partition("e")
    return float(10.0 ** (int(power or 0) - len(mantissa.partition(".")[2]))) * _scale(copy, unit)


class _Decider:
    def __init__(self, reader: _Reader, reporting: periods.Span | None = None) -> None:
        self.r = reader
        self.reporting = reporting
        self.grid = reader.grid

    def line(self, line: LineRef, got: _Collected, out: LineLocated) -> None:
        unit = _canonical(got.unit_text)  # the workbook's own unit, never the line's
        if len(got.tables) > 1:
            self._one_table(got, unit)
        if len(got.tables) > 1:  # the line is in two totals tables: which one is this year's is not said
            for name, copies in got.totals.items():
                value_id = _KIND_VALUE.get(name, name if "." in name else None)
                if value_id is not None and copies:
                    out.ambiguous.setdefault(value_id, []).extend((c.cell.sheet, c.cell.ref) for c in copies)
            got.totals = defaultdict(list)
            got.identity = None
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
        self._single(got, "carbon", "carbon_content", None, out, "the line's carbon content")
        self._stated_conversion(unit, out)
        for gas in GASES:
            self._ef(line, got, gas, unit, out)
            self._output(got, f"mass.{gas}", f"mass.{gas}", False, out, "the line's mass, before the share")
            self._output(got, f"co2e.{gas}", f"co2e.{gas}", True, out, "the line's mtCO2e, before the share")
            self._output(got, f"mass_share.{gas}", f"mass_share.{gas}", False, out, "the line's mass after the share")
        # which CO2e is before the share and which after: only what the headers say
        explicit_total, explicit_sum = got.totals.get("total"), got.totals.get("sum_co2e")
        totalled, plain = got.totals.get("co2e_total"), got.totals.get("co2e_plain")
        total_from = "total" if explicit_total else "co2e_total" if totalled and not plain else None
        sum_from = "sum_co2e" if explicit_sum else "co2e_plain" if plain else \
            "co2e_total" if totalled and explicit_total else None
        if sum_from:
            self._output(got, sum_from, "sum_co2e", True, out, "the gases added, before the share")
        if total_from:
            self._output(got, total_from, "total", True, out, "the line total after the share")
        share = got.totals.get("share") or [c for record in got.records for c in record if c.kind.name == "share"]
        picked, others, ambiguous = _pick(share)
        if ambiguous:
            out.ambiguous["share"] = [(c.cell.sheet, c.cell.ref) for c in others]
        elif picked is not None and picked.cell.number is not None and 0 <= picked.cell.number <= 100:
            share_unit = "fraction" if picked.cell.number <= 1 else "%"
            out.found["share"] = _found("share", picked.cell, "the line's consolidated share", unit=share_unit,
                                        others=others)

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

    def _records(self, got: _Collected, unit: str | None, out: LineLocated) -> None:
        if len(got.titled) > 1:
            return  # two tables of records: a second meter, or the same bills again. Which is not said
        kept = [(record, c) for record in got.records for c in record
                if c.kind.name == "activity" and c.cell.number is not None]
        cells = [c for _, c in kept]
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
        lower = [c for c in (line_level or per_record) if c.kind.lower]
        line_level, per_record = [c for c in line_level if not c.kind.lower], [c for c in per_record if not c.kind.lower]
        for n, copy in enumerate(lower, start=1):
            out.found[f"lhv.{n}"] = _found(f"lhv.{n}", copy.cell, "a lower (net) heating value",
                                           unit=_rate_unit(copy.kind, copy.unit or unit))
        conversions: list[_Copy] = []
        hhvs: list[_Copy] = []
        for copy in line_level + per_record:
            copy_unit = copy.unit or unit
            fixed = None
            if copy_unit and fuel_units.dimension_of(copy_unit) == fuel_units.ENERGY:
                into = fuel_units.canonical_unit(copy.kind.energy or "MMBtu")
                fixed = fuel_units.convert_exact(1, copy_unit, into) if into else None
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
        for cell in self.grid.all_cells():
            pair = _CONVERSION.match(norm(cell.text)) if cell.number is None else None
            if pair is None or _canonical(pair[1]) != unit or _canonical(pair[2]) != "MMBtu":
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
        for cell in self.grid.all_cells():
            if not cell.number or (cell.sheet, cell.row) in self.r.line_cells or self._row_fuel(cell.sheet, cell.row) != family \
                    or self.r.vehicles(cell.sheet, cell.row):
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
        for cell in self.grid.all_cells():
            if cell.number is None or not _same(cell.number, value) or (cell.sheet, cell.row) in self.r.line_cells:
                continue
            if self._row_fuel(cell.sheet, cell.row) != family or self.r.vehicles(cell.sheet, cell.row):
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
                if label is None or label.column > 3 or any(self.r.facilities.match(c.text) for c in cells):
                    continue
                text = norm(label.text)
                prefix = "category.stationary" if _CATEGORY.match(text) else "scope1" if _SCOPE1.match(text) else None
                if prefix is None:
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


def locate(grid: Grid, lines: Sequence[LineRef], year: int | None = None, reporting: periods.Span | None = None
           ) -> Located:
    """Every company value the rules can place, per line and engagement-wide. Nothing is guessed. ``year``: the
    engagement's reporting year, when known. ``reporting``: its reporting period, for a record's month without a year."""

    reader = _Reader(grid, lines)
    reader.year = year
    reader.skipped = skipped_sheets(grid, year)
    for sheet in grid.sheets:
        if sheet not in reader.skipped:
            reader.row_lines(sheet)
    for sheet in grid.sheets:
        if sheet not in reader.skipped:
            reader.column_lines(sheet)
    for sheet in grid.sheets:
        if sheet not in reader.skipped:
            reader.titled_lines(sheet)
    decider = _Decider(reader, reporting)
    located = Located(vehicle_rows={(s, r) for s in grid.sheets for r in grid.rows(s) if reader.vehicles(s, r)})
    for line in lines:
        out = located.line(line.key)
        got = reader.collected.get(line.key)
        if got is not None:
            decider.line(line, got, out)
    decider.engagement(located)
    return located
