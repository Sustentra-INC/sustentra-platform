"""Company figures stated in thousands or millions ("Quantity ('000 gal)", "All figures in thousands"), by the one rule of
every reader (``scale_marks``). A company value has no way to be held for a person, so it is not multiplied either: it
is given no unit, and ``values.drop_uncertain_units`` then leaves it empty. Pure: no I/O."""

from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache

from backend.app.domain import fuel_units
from backend.app.services import scale_marks
from backend.app.services.company_column.about import norm
from backend.app.services.company_column.grid import Cell, Grid, parse_a1
from backend.app.services.company_column.values import Found, is_line_total

_CO2 = re.compile(r"(?<![a-z0-9])(?:k?g|m?t|lbs?)?\s?co\s?[2\u2082]\s?-?(?:e|eq)?(?![a-z0-9])|\bemissions?\b", re.I)
_RATE = re.compile(r"\bper\b|/|\beach\b", re.I)
_HEADING_ROWS = 4  # rows of headings read over a column


@lru_cache(maxsize=20000)
def marks(text: str) -> tuple[scale_marks.Mark, ...]:
    """The marks of a heading, a label or a unit cell. A factor's own ("kg per thousand gal") count too, and so do those
    of emissions ("'000 tCO2e"). One that is a unit's printed name ("thousand cubic feet") is that unit, not a scale."""

    if not scale_marks.QUICK.search(text):
        return ()
    plain = _RATE.sub(lambda m: "," + " " * (len(m.group(0)) - 1), _CO2.sub("tonnes ", text))
    return tuple(m for m in scale_marks.grid_marks([plain]) if not m.name)


def _of_outputs(mark: scale_marks.Mark) -> bool:
    return mark.of is None or fuel_units.dimension_of(mark.of) == fuel_units.MASS


class Marked:
    """The marks of one workbook, and the company figures they may be meant for."""

    def __init__(self, grid: Grid) -> None:
        self.grid = grid
        self.by_row: dict[tuple[str, int], list[Cell]] = {}
        self.notes: list[tuple[str | None, scale_marks.Mark, bool]] = []  # (sheet, or None: every sheet; mark; of CO2)
        numbers = {c.sheet for c in grid.all_cells() if c.number is not None}
        for sheet in grid.sheets:
            self.notes += [(sheet, m, _CO2.search(sheet) is not None) for m in scale_marks.sheet_marks(sheet)]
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
                self.notes += [(cell.sheet if cell.sheet in numbers else None, m, _CO2.search(cell.text) is not None)
                               for m in reaching]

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
            over = own or next((c for c in reversed(row) if c.column < cell.column), None)
            if over is not None:
                out.append(over.text)
                last = r
        return out

    def scaled(self, item: Found) -> bool:
        place = parse_a1(item.cell)
        cell = self.grid.get(item.sheet, *place) if place else None
        if cell is None:
            return False
        output = is_line_total(item.value_id) and not item.value_id.startswith("activity.") \
            or item.value_id.startswith(("category.", "scope1."))
        said = [m for text in self._headings(cell) for m in marks(text)]
        said += [m for c in self.by_row.get((cell.sheet, cell.row), ()) for m in marks(c.text)]
        said += marks(cell.text) if cell.number is None else ()
        if any(_of_outputs(m) for m in said) or (said and not output):
            return True
        return any((sheet is None or sheet == cell.sheet) and (_of_outputs(m) if output else not co2 or m.of is None)
                   for sheet, m, co2 in self.notes)


def without_scaled_units(grid: Grid, found: dict[str, Found], marked: Marked | None = None) -> None:
    """Takes the unit from every figure that may be in thousands or millions of it."""

    marked = marked or Marked(grid)
    if not marked.by_row and not marked.notes and not any(
            scale_marks.QUICK.search(item.quote) for item in found.values()):
        return
    for value_id, item in list(found.items()):
        if item.unit and marked.scaled(item):
            found[value_id] = replace(item, unit=None)
