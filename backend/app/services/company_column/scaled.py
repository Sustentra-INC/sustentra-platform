"""Company figures stated in thousands or millions ("Quantity ('000 gal)", "All figures in thousands"), by the one rule of
every reader (``scale_marks``). A company value has no way to be held for a person, so it is not multiplied either: it
is given no unit, and ``values.drop_uncertain_units`` then leaves it empty. Pure: no I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from backend.app.domain import fuel_units
from backend.app.services import scale_marks
from backend.app.services.company_column.about import norm
from backend.app.services.company_column.grid import Cell, Grid, parse_a1
from backend.app.services.company_column.values import Found, is_line_total

_CO2 = re.compile(r"(?<![a-z0-9])(?:k?g|m?t|lbs?)?\s?co\s?[2\u2082]\s?-?(?:e|eq)?(?![a-z0-9])|\bemissions?\b", re.I)
_RATE = re.compile(r"\bper\b|/|\beach\b", re.I)
_RATES = frozenset(("ef", "hhv", "lhv", "carbon_content", "unit_conversion"))  # figures per unit, not amounts
_HEADING_ROWS = 4  # rows of headings read over a column


@dataclass(frozen=True)
class Said:
    """A mark, and whether it is a factor's own ("kg per thousand gallons"): that says nothing of an amount."""

    mark: scale_marks.Mark
    rate: bool


@lru_cache(maxsize=20000)
def marks(text: str) -> tuple[Said, ...]:
    """The marks of a heading, a label, a note or a unit cell. A factor's own count too, apart, and so do those of
    emissions ("'000 tCO2e"). One that is a unit's printed name ("thousand cubic feet") is that unit, not a scale; one
    about money or people is none of ours."""

    if not scale_marks.QUICK.search(text):
        return ()
    plain = _CO2.sub(lambda m: "tonnes".ljust(len(m.group(0))), text)
    own = {m.start for m in scale_marks.grid_marks([plain])}
    rated = _RATE.sub(lambda m: "," + " " * (len(m.group(0)) - 1), plain)
    return tuple(Said(m, m.start not in own) for m in scale_marks.grid_marks([rated])
                 if not m.name and not scale_marks.about_other(plain, m.start, m.end))


def of_amounts(text: str) -> bool:
    """Whether a heading, a unit cell or a title says that the amounts under it are in thousands or millions."""

    return any(not said.rate for said in marks(text))


def _of_outputs(mark: scale_marks.Mark) -> bool:
    return mark.of is None or fuel_units.dimension_of(mark.of) == fuel_units.MASS


class Marked:
    """The marks of one workbook, and the company figures they may be meant for."""

    def __init__(self, grid: Grid) -> None:
        self.grid = grid
        self.by_row: dict[tuple[str, int], list[Cell]] = {}
        self.notes: list[tuple[str | None, Said, bool]] = []  # (sheet, or None: every sheet; mark; of CO2)
        numbers = {c.sheet for c in grid.all_cells() if c.number is not None}
        for sheet in grid.sheets:
            self.notes += [(sheet, Said(m, False), _CO2.search(sheet) is not None) for m in scale_marks.sheet_marks(sheet)]
        for cell in grid.all_cells():
            if not marks(cell.text):
                continue
            row = grid.row(cell.sheet, cell.row)
            if cell.number is not None and len(row) > 1:
                continue
            self.by_row.setdefault((cell.sheet, cell.row), []).append(cell)
            if cell.number is None and (len(row) == 1 or (
                    not any(c.number is not None for c in row) and scale_marks.reaches(cell.text))):
                reaching = scale_marks.note_reaches(_CO2.sub(" tonnes ", cell.text))
                said = [Said(m, False) for m in reaching] + [m for m in marks(cell.text) if m.rate]
                self.notes += [(cell.sheet if cell.sheet in numbers else None, m, _CO2.search(cell.text) is not None)
                               for m in said]

    def _headings(self, cell: Cell) -> list[str]:
        """The headings over a cell: the nearest row of text above it and up to three more right over that one, a blank
        taking the merged heading on its left; and the unit row right under them."""

        out: list[str] = []
        last = None
        for r in range(cell.row - 1, 0, -1):
            own = self.grid.get(cell.sheet, r, cell.column)
            row = self.grid.row(cell.sheet, r)
            alone = len(row) == 1 and bool(marks(row[0].text))  # "000" in a row of its own
            if not alone and any(c.number is not None and not 1900 <= c.number <= 2100 for c in row):
                if last is not None and row[0].number is None and norm(row[0].text) in ("unit", "units", "uom"):
                    continue
                if last is not None:
                    break
                continue
            if last is None and own is None:
                continue
            if last is not None and (last - r > 1 or len(out) >= _HEADING_ROWS):
                break
            if last is not None and len(row) == 1 and re.search(r"[a-z]{2}", scale_marks.beside_units(row[0].text), re.I):
                last = r  # a title or a note over the table, not this column's heading: judged as a note
                continue
            over = own or next((c for c in reversed(row) if c.column < cell.column), None)
            if over is not None:
                out.append(over.text)
                last = r
        return out

    def scaled(self, item: Found) -> bool:
        return self.scaled_at(item.value_id, item.sheet, item.cell)

    def scaled_at(self, value_id: str, sheet: str, ref: str) -> bool:
        place = parse_a1(ref)
        cell = self.grid.get(sheet, *place) if place else None
        if cell is None:
            return False
        output = is_line_total(value_id) and not value_id.startswith("activity.") \
            or value_id.startswith(("category.", "scope1."))
        rate = value_id.split(".")[0] in _RATES
        said = [m for text in self._headings(cell) for m in marks(text)]
        said += [m for c in self.by_row.get((cell.sheet, cell.row), ()) for m in marks(c.text)]
        said += marks(cell.text) if cell.number is None else ()
        said = [m for m in said if rate or not m.rate]
        if any(_of_outputs(m.mark) for m in said) or (said and not output):
            return True
        return any((over is None or over == cell.sheet) and (m.rate if rate else not m.rate and (
            _of_outputs(m.mark) if output else not co2 or m.mark.of is None)) for over, m, co2 in self.notes)


def without_scaled_units(grid: Grid, found: dict[str, Found], marked: Marked | None = None) -> None:
    """Takes the unit from every figure that may be in thousands or millions of it."""

    marked = marked or Marked(grid)
    if not marked.by_row and not marked.notes and not any(
            scale_marks.QUICK.search(item.quote) for item in found.values()):
        return
    for value_id, item in list(found.items()):
        if item.unit and marked.scaled(item):
            found[value_id] = replace(item, unit=None)
