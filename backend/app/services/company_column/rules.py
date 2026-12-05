"""The rules that locate company values in a workbook, whatever its layout (``docs/company-column.md`` section 2).

No layout is assumed. A calculation line is found where a facility and a fuel are named together:

* **a row**: one cell names the facility (its Setup id, name, or a word of the name no other facility has) and one
  starts with the fuel; the values are the row's other cells, each named by its column header;
* **a column**: a header row names facilities (a blank cell takes the merged cell on its left) and a row just below
  names the fuels; the values are the column's cells, each named by its row label, unit column and the section
  heading above it ("Emissions, 100%" / "CO2" / "t").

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
from dataclasses import dataclass, field

from backend.app.domain import fuel_units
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
_CATEGORY = re.compile(r"^(?:total )?stationary(?: combustion)?(?: emissions)?(?: total)?$")
_SCOPE1 = re.compile(r"^(?:total )?scope 1(?: total| emissions)?$")
_GWP_HEADING = re.compile(r"\bgwps?\b|global warming potential")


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
    name: str  # activity, unit, converted, heat, carbon, ef, mass, co2e, sum_co2e, share, mass_share, total, scope,
    #            ef_source, basis, period
    gas: str | None = None
    numerator: str | None = None  # a factor's mass unit (kg, g, lb)
    per: str | None = None  # a rate's denominator as printed ("mmbtu", "unit", "gal")


def _gas_of(words: list[str]) -> str | None:
    gases = {_GAS_TOKEN[w] for w in words if w in _GAS_TOKEN}
    return next(iter(gases)) if len(gases) == 1 else None


def classify(context: str) -> Kind | None:
    """What a column header or row label (with its section and unit column) names. None: not a company value."""

    text = norm(context)
    words = tokens(context)
    if not words:
        return None
    gas = _gas_of(words)
    co2e = any(w in ("co2e", "co2eq") for w in words) or "co2 e" in text or "co2-e" in text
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
        return Kind("period")
    if "gwp" in words or "warming" in words:
        return None  # engagement-wide (``_gwps``)
    if "carbon content" in text:
        return Kind("carbon", per=per_unit)
    factor = "factor" in words or "factors" in words or "ef" in words or re.search(r"\b(kg|g|lb)\s*(per|/)", text)
    if factor and gas and not co2e:
        numerator = next((w for w in words if w in ("kg", "g", "lb", "lbs")), None)
        return Kind("ef", gas, numerator=numerator, per=per_unit)
    if "heat content" in text or "hhv" in words or "heating value" in text or "conversion" in words or \
            re.search(r"\b(mm)?btu per\b", text):
        return Kind("heat", per=per_unit)
    if co2e:
        if share:
            return None if gas else Kind("total")
        return Kind("co2e", gas) if gas else Kind("sum_co2e")
    if gas:
        return Kind("mass_share", gas) if share else Kind("mass", gas)
    if share or "%" in text:
        return Kind("share")
    if "energy" in words or text in ("mmbtu", "(mmbtu)"):
        return Kind("converted")
    if any(w in ("quantity", "qty", "consumption", "usage", "used", "volume", "amount", "activity", "delivered",
                 "purchased") for w in words):
        return Kind("activity")
    if fuel_units.canonical_unit(text) is not None:  # a header that is a unit only: "Gallons", "Therms"
        return Kind("activity")
    return None


# --- what the rules collect for a line before deciding ------------------------------------------------------------
@dataclass
class _Copy:
    cell: Cell
    kind: Kind
    unit: str | None = None  # the activity unit on the same row or column, canonical


@dataclass
class _Collected:
    identity: list[tuple[str, Cell]] | None = None
    records_identity: list[tuple[str, Cell]] | None = None
    totals: dict[str, list[_Copy]] = field(default_factory=lambda: defaultdict(list))
    records: list[list[_Copy]] = field(default_factory=list)  # one list per record row
    records_source: tuple[str, ...] | None = None
    unit_text: str | None = None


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

    def line_of(self, facility: str | None, family: str | None) -> LineRef | None:
        found = self.by.get((facility or "", family or ""), [])
        return found[0] if len(found) == 1 else None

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
            if line is None or header is None:
                continue
            blocks[header].append((row, line, facilities[0][0], fuels[0][0]))
        for header, rows in blocks.items():
            heads = {c.column: c.text for c in self.grid.row(sheet, header)}
            kinds = {col: classify(text) for col, text in heads.items()}
            counts: dict[str, int] = defaultdict(int)
            for _, line, _, _ in rows:
                counts[line.key] += 1
            records = any(n > 1 for n in counts.values()) or any(k is not None and k.name == "period"
                                                                 for k in kinds.values()) \
                or _MONTH.match(norm(sheet)) is not None
            signature = tuple(norm(heads[c]) for c in sorted(heads))
            for row, line, fac, fuel in rows:
                self._take_row(sheet, row, line, fac, fuel, kinds, records, signature)

    def _header_row(self, sheet: str, row: int) -> int | None:
        for r in range(row - 1, max(0, row - 40), -1):
            cells = self.grid.row(sheet, r)
            if not cells:
                continue
            if _is_header_row(cells) and not any(self.facilities.match(c.text) for c in cells):
                return r
        return None

    def _take_row(self, sheet: str, row: int, line: LineRef, fac: Cell, fuel: Cell, kinds: dict[int, Kind | None],
                  records: bool, signature: tuple[str, ...]) -> None:
        got = self.collected[line.key]
        cells = {c.column: c for c in self.grid.row(sheet, row)}
        unit_cell = next((cells[c] for c, k in kinds.items() if k is not None and k.name == "unit" and c in cells), None)
        unit = _canonical(unit_cell.text) if unit_cell else None
        identity = [("facility", fac), ("fuel", fuel)] + [
            ("scope", cells[c]) for c, k in kinds.items() if k is not None and k.name == "scope" and c in cells]
        copies = [_Copy(cells[c], k, unit) for c, k in kinds.items() if k is not None and c in cells
                  and c not in (fac.column, fuel.column)]
        if unit_cell is not None and got.unit_text is None:
            got.unit_text = unit_cell.text
        if records:
            if got.records_source is None:
                got.records_source = signature
            if got.records_source != signature:
                return
            got.records.append(copies)
            if got.records_identity is None:
                got.records_identity = identity
            return
        if got.identity is None:
            got.identity = identity
        for copy in copies:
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
                if got.identity is None:
                    got.identity = [("facility", fac), ("fuel", fuel)]
                if kind.name == "scope":
                    got.identity.append(("scope", cell))
                    continue
                if kind.name == "unit":
                    got.unit_text = got.unit_text or cell.text
                    continue
                got.totals[kind.name if kind.gas is None else f"{kind.name}.{kind.gas}"].append(_Copy(cell, kind))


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
    """A heat content's or conversion's unit: MMBtu (or Btu) per the activity unit, as the header says."""

    per = None if kind.per in (None, "unit") else _canonical(kind.per)
    per = per or unit
    return f"MMBtu/{per}" if per else None


def _found(value_id: str, cell: Cell, reason: str, *, unit: str | None, others: Iterable[_Copy | Cell] = (),
           parts: tuple[tuple[str, str, str], ...] = ()) -> Found:
    also = []
    for other in others:
        c = other.cell if isinstance(other, _Copy) else other
        if (c.sheet, c.ref) != (cell.sheet, cell.ref) and (c.sheet, c.ref) not in also:
            also.append((c.sheet, c.ref))
    value: float | str = cell.number if cell.number is not None else cell.text
    return Found(value_id, value, unit, cell.sheet, cell.ref, cell.text, ORIGIN, reason, tuple(also), parts)


class _Decider:
    def __init__(self, reader: _Reader) -> None:
        self.r = reader
        self.grid = reader.grid

    def line(self, line: LineRef, got: _Collected, out: LineLocated) -> None:
        unit = _canonical(got.unit_text) or line.unit
        identity = got.identity or got.records_identity
        if identity:
            facility = next(c for w, c in identity if w == "facility")
            fuel = next(c for w, c in identity if w == "fuel")
            parts = tuple((w, c.sheet, c.ref) for w, c in identity)
            out.found["identity"] = Found("identity", f"{facility.text} / {fuel.text}", None, facility.sheet,
                                          facility.ref, facility.text, ORIGIN, "the row or column naming the line",
                                          (), parts)
        self._single(got, "activity", "activity.total", unit, out, "the line's activity total")
        self._records(got, unit, out)
        self._heat(got, unit, out)
        self._single(got, "converted", "activity.converted", "MMBtu", out, "the line's converted activity")
        self._single(got, "carbon", "carbon_content", None, out, "the line's carbon content")
        for gas in GASES:
            self._ef(line, got, gas, unit, out)
            self._single(got, f"mass.{gas}", f"mass.{gas}", "t", out, "the line's mass, before the share")
            self._single(got, f"co2e.{gas}", f"co2e.{gas}", "t CO2e", out, "the line's mtCO2e, before the share")
            self._single(got, f"mass_share.{gas}", f"mass_share.{gas}", "t", out, "the line's mass after the share")
        self._single(got, "sum_co2e", "sum_co2e", "t CO2e", out, "the gases added, before the share")
        self._single(got, "total", "total", "t CO2e", out, "the line total after the share")
        share = got.totals.get("share") or [c for record in got.records for c in record if c.kind.name == "share"]
        picked, others, ambiguous = _pick(share)
        if ambiguous:
            out.ambiguous["share"] = [(c.cell.sheet, c.cell.ref) for c in others]
        elif picked is not None and picked.cell.number is not None:
            share_unit = "fraction" if 0 < picked.cell.number <= 1 else "%"
            out.found["share"] = _found("share", picked.cell, "the line's consolidated share", unit=share_unit,
                                        others=others)

    def _single(self, got: _Collected, name: str, value_id: str, unit: str | None, out: LineLocated,
                reason: str) -> None:
        picked, others, ambiguous = _pick(got.totals.get(name, []))
        if ambiguous:
            out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
        elif picked is not None:
            out.found[value_id] = _found(value_id, picked.cell, reason, unit=unit, others=others)

    def _records(self, got: _Collected, unit: str | None, out: LineLocated) -> None:
        cells = [c for record in got.records for c in record if c.kind.name == "activity" and c.cell.number is not None]
        total = out.found.get("activity.total")
        adds_up = isinstance(total, Found) and isinstance(total.value, float) and \
            _same(sum(c.cell.number or 0.0 for c in cells), total.value)
        for n, copy in enumerate(cells, start=1):
            record_unit = copy.unit or (unit if adds_up else None)
            out.found[f"activity.record.{n}"] = _found(f"activity.record.{n}", copy.cell, "an activity record",
                                                       unit=record_unit)

    def _heat(self, got: _Collected, unit: str | None, out: LineLocated) -> None:
        line_level = [c for c in got.totals.get("heat", []) if c.cell.number is not None]
        per_record = [c for record in got.records for c in record if c.kind.name == "heat" and c.cell.number is not None]
        conversions: list[_Copy] = []
        hhvs: list[_Copy] = []
        for copy in line_level + per_record:
            copy_unit = copy.unit or unit
            fixed = None
            if copy_unit and fuel_units.dimension_of(copy_unit) == fuel_units.ENERGY:
                fixed = fuel_units.convert_exact(1, copy_unit, "MMBtu")
            if fixed is not None and _same(copy.cell.number or 0.0, fixed):
                conversions.append(copy)
            elif copy in line_level or not line_level:
                hhvs.append(copy)
        if conversions:
            picked, others, ambiguous = _pick(conversions)
            if picked is not None:
                out.found["unit_conversion"] = _found(
                    "unit_conversion", picked.cell, "the fixed conversion of the activity unit to MMBtu",
                    unit=_rate_unit(picked.kind, picked.unit or unit), others=others)
        for n, copy in enumerate(hhvs, start=1):
            out.found[f"hhv.{n}"] = _found(f"hhv.{n}", copy.cell, "a heat content",
                                           unit=_rate_unit(copy.kind, copy.unit or unit) if copy.kind.per else None)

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
                out.found[value_id] = _found(value_id, cell, "the factor table row this line's factor is copied from",
                                             unit=self._ef_unit(gas, picked.kind, row_basis or basis, unit),
                                             others=[picked, *others])
                return
            out.found[value_id] = _found(value_id, picked.cell, "the factor on the line's calculation",
                                         unit=self._ef_unit(gas, picked.kind, basis, unit), others=others)
            return
        direct = self._factor_row(family, gas, "mmbtu" if "unit_conversion" in out.found or any(
            k.startswith("hhv.") for k in out.found) else unit)
        if isinstance(direct, str):
            out.ambiguous[value_id] = []
        elif direct is not None:
            cell, kind, row_basis = direct
            out.found[value_id] = _found(value_id, cell, "the factor table row for this fuel",
                                         unit=self._ef_unit(gas, kind, row_basis, unit))

    def _basis(self, got: _Collected) -> str | None:
        texts = [c.cell.text for c in got.totals.get("basis", [])] + [
            c.cell.text for record in got.records for c in record if c.kind.name == "basis"]
        return texts[0] if texts else None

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
        return f"{numerator}/{per}" if per else None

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
            if self._row_fuel(cell.sheet, cell.row) != family:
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

    def _factor_row(self, family: str, gas: str, want: str | None) -> tuple[Cell, Kind, str | None] | str | None:
        """A factor read straight from the factor table (the line's calculation shows none): the one row for the
        fuel with a factor for the gas, or the one whose basis is ``want`` (MMBtu, or the activity unit)."""

        rows: list[tuple[Cell, Kind, str | None]] = []
        for sheet in self.grid.sheets:
            for row in self.grid.rows(sheet):
                if (sheet, row) in self.r.line_cells or self._row_fuel(sheet, row) != family:
                    continue
                for cell in self.grid.row(sheet, row):
                    if cell.number is None:
                        continue
                    kind = classify(_header_above(self.grid, sheet, row, cell.column) + " factor")
                    if kind is not None and kind.name == "ef" and kind.gas == gas:
                        rows.append((cell, kind, self._row_basis(sheet, row, family)))
                        break
        if len(rows) > 1 and want:
            wanted = [r for r in rows if r[2] and (_canonical(norm(r[2]).replace("per ", "")) == _canonical(want) or
                                                   want == "mmbtu" and "mmbtu" in norm(r[2]))]
            rows = wanted or rows
        if len(rows) == 1:
            return rows[0]
        return "ambiguous" if rows else None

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
        out.found["ef_source"] = _found("ef_source", pick, "the text naming the emission factor source", unit=None,
                                        others=others)

    def _totals(self, out: LineLocated) -> None:
        hits: dict[str, list[_Copy]] = defaultdict(list)
        for sheet in self.grid.sheets:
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
                    if kind.name in ("sum_co2e", "total"):
                        hits[f"{prefix}.co2e"].append(_Copy(cell, kind))
                    elif kind.name == "mass" and kind.gas and prefix == "category.stationary":
                        hits[f"{prefix}.{kind.gas}"].append(_Copy(cell, kind))
        for value_id, copies in hits.items():
            picked, others, ambiguous = _pick(copies)
            if ambiguous:
                out.ambiguous[value_id] = [(c.cell.sheet, c.cell.ref) for c in others]
            elif picked is not None:
                out.found[value_id] = _found(value_id, picked.cell, "the row that names this total",
                                             unit="t CO2e" if value_id.endswith("co2e") else "t", others=others)


def locate(grid: Grid, lines: Sequence[LineRef]) -> Located:
    """Every company value the rules can place, per line and engagement-wide. Nothing is guessed."""

    reader = _Reader(grid, lines)
    for sheet in grid.sheets:
        reader.row_lines(sheet)
    for sheet in grid.sheets:
        reader.column_lines(sheet)
    decider = _Decider(reader)
    located = Located()
    for line in lines:
        out = located.line(line.key)
        got = reader.collected.get(line.key)
        if got is not None:
            decider.line(line, got, out)
    decider.engagement(located)
    return located
