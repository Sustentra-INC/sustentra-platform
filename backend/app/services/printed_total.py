"""PRO-161: the total a table prints under the figures a record adds up.

Every reader leaves a table's total row out, so nothing is counted twice, and the record adds up the rows itself. This
module finds that row again, once the values are read, and keeps only where its figure is and what it says
(``KEY`` on the first of the figures' source references). It is never a record and never added to anything: the record
points at it when it is the sum (``document_record`` route), and says so in a sentence when it is not.

A total that is not the sum is kept only on evidence that it is this column's own: every word of its row is one a
table's total is named with (``_OWN``), its unit and year are the figures', it has no more decimals than they have, and
it stands right under them. "Total cost", "Total CCF" under therms, last quarter's total or a later section's say
nothing. It is kept with ``DIFFERS``, without which a sum that is no longer the printed total (a month was rejected) is
not said to be another number.

It works from the document's rows and the places the values were read at, so it is the same for every reader (rules or
AI, spreadsheet, CSV, Word or PDF). It keeps nothing when unsure: the figures are not all in one column, two totals
could be meant, or the column of the total is not certain.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from backend.app.domain import fuel_units
from backend.app.services import bill_alternate
from backend.app.services.printed_values import QUANTITY, SECOND, UNIT, number_of

log = logging.getLogger(__name__)

KEY = "printed_total"
DIFFERS = "differs"
FIELDS = (QUANTITY, SECOND)
NEAR = 3  # a total that is not the sum is only taken for the table's own this many rows under its last figure

_TOTAL = re.compile(r"\btotals?\b", re.IGNORECASE)
_PART = re.compile(r"\bsub[- ]?totals?\b", re.IGNORECASE)
_OTHER = re.compile(r"\b(?:prior|previous|last|l\.?y|p\.?y|ytd|to[- ]date|budget\w*|average|avg|estimated|forecast\w*|target)\b", re.IGNORECASE)
_AMOUNT = re.compile(r"^(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?:\s+([A-Za-z][A-Za-z³. ]*))?$")  # "43,067", "43,067 therms"
_YEAR = re.compile(r"^(?:fy|cy)?((?:19|20)\d\d)$")
_DAY = re.compile(r"^(\d{4})-\d\d-\d\d")
_WRITTEN = frozenset({"statement_date", "due_date"})  # dates of the document, not of what was used

_WHOLE = frozenset({"grand", "annual", "yearly", "year", "overall", "all", "combined"})  # of every line, whatever is between them
_OWN = _WHOLE | {"total", "totals", "sum", "for", "the", "of", "in", "calendar", "usage", "use", "used", "consumption", "consumed",
                 "quantity", "volume", "billed", "metered", "gas", "natural", "fuel", "energy", "electricity"}
_LINES = frozenset({"month", "months", "bills", "periods"})


def _amount_and_unit(text: Any) -> tuple[Decimal, str | None] | None:
    found = _AMOUNT.match(" ".join(str(text or "").split()))
    number = number_of(found.group(1)) if found else None
    if found is None or number is None:
        return None
    unit = fuel_units.unit_named(found.group(2), thermal=True) if found.group(2) else None
    return None if found.group(2) and unit is None else (number, unit)  # "2025 Total" is a label


def _amount(text: Any) -> Decimal | None:
    found = _amount_and_unit(text)
    return found[0] if found else None


def _places(number: Decimal) -> int:
    return max(0, -int(number.as_tuple().exponent))


def rounding(numbers: Sequence[Decimal]) -> Decimal:
    """How far apart a printed total and the sum of its lines can be by rounding: half of its last place for each."""

    return sum((Decimal(1).scaleb(-_places(n)) / 2 for n in numbers), Decimal(0))


@dataclass(frozen=True)
class Column:
    """The figures added up: where each is, and what their total would be named with."""

    cells: list[tuple[Any, Any]]
    units: frozenset[str]
    years: frozenset[str]  # the year each figure's period ends in


def _reference(extractor: Any, parser_output: dict[str, Any], row: Any, cell: Any, document_id: str) -> dict[str, Any]:
    from backend.app.services.stationary_combustion_extractor import CONF_TABLE, Located

    found = extractor._source_reference(parser_output, Located(cell.text, [cell], row, CONF_TABLE), document_id)
    return {k: found.get(k) for k in ("page_number", "sheet_name", "cell_or_range", "bounding_box", "parser_block_ids")}


def _cell_of(item: dict[str, Any], by_block: dict[str, list[tuple[Any, Any]]], reference_of: Any) -> tuple[Any, Any] | None:
    """The (row, cell) a value was read at: the one cell of its block that holds its number."""

    source = item.get("source_reference") or {}
    number = _amount(item.get("raw_value"))
    if number is None:
        return None
    here = [(row, cell) for block in dict.fromkeys(source.get("parser_block_ids") or [])
            for row, cell in by_block.get(str(block), []) if _amount(cell.text) == number]
    if len(here) > 1:  # two columns of a row with the same figure: the one its reference names
        here = [(row, cell) for row, cell in here
                if all(reference_of(row, cell).get(k) == source.get(k) for k in ("cell_or_range", "bounding_box"))]
    return here[0] if len(here) == 1 else None


def _in_column(cell: Any, column: Sequence[Any]) -> bool:
    first = column[0]
    if first.box:
        if not cell.box:
            return False
        left, right = max(c.left for c in column), min(c.right for c in column)
        if left >= right:  # the figures do not share a strip of the page: no column
            return False
        return bool(cell.left < right and left < cell.right)
    if first.column is not None:
        return bool(cell.column == first.column)
    return bool(cell.box is None and cell.column is None and cell.part == first.part)


def _words(row: Any) -> str:
    return " ".join(c.text for c in row.cells if _amount(c.text) is None and re.search(r"[A-Za-z]", c.text))


def _year_of(token: str) -> str | None:
    found = _YEAR.match(token)
    return found.group(1) if found else None


def _names(row: Any, cell: Any, column: Column) -> set[str] | None:
    """The words of a total row that is named as this column's own total, None for any other."""

    tokens = re.findall(r"[a-z0-9³]+", _words(row).lower())
    stated = _amount_and_unit(cell.text)
    units = [stated[1]] if stated and stated[1] else []
    years = [y for t in tokens if (y := _year_of(t))]
    years += [y for c in row.cells if c is not cell and (y := _year_of(c.text.strip()))]  # "Total | 2024 | 20,100"
    at = 0
    while at < len(tokens):
        token = tokens[at]
        size = 1
        if token.isdigit() and not _year_of(token):
            if int(token) != len(column.cells) or not _LINES & set(tokens[at + 1:at + 2]):
                return None
            size = 2
        elif token not in _OWN and not _year_of(token):
            size = next((n for n in (3, 2, 1) if fuel_units.unit_named(" ".join(tokens[at:at + n]))), 0)
            if not size:
                return None
            units.append(str(fuel_units.unit_named(" ".join(tokens[at:at + size]))))
        at += size
    if any(column.units != {u} for u in units) or any(column.years != {y} for y in years):
        return None
    return {*tokens, *(["year"] if years else [])}


def _find(rows: Sequence[Any], column: Column) -> tuple[Any, Any, bool] | None:
    """The row and cell of the column's total, and whether it is another number than the figures add up to."""

    places = {(row.sheet, bool(cell.box), None if cell.box else cell.column if cell.column is not None else ("part", cell.part))
              for row, cell in column.cells}
    if len(places) != 1:
        return None
    cells = [cell for _, cell in column.cells]
    numbers = {row.index: n for row, cell in column.cells if (n := _amount(cell.text)) is not None}
    if len(numbers) != len(cells):  # two figures of one row
        return None
    added = sum(numbers.values(), Decimal(0))
    first, last = min(numbers), max(numbers)
    between = [r for r in rows[first + 1:last] if r.index not in numbers and not r.hidden and _words(r)]
    parted = any(not _PART.search(_words(r)) for r in between)  # other totals or headings among the lines
    group = sum((n for i, n in numbers.items() if not between or i > between[-1].index), Decimal(0))
    equal: list[tuple[bool, Decimal, int, tuple[Any, Any]]] = []
    near: list[tuple[Any, Any]] = []
    under = True  # nothing but totals between the last figure and this row
    from backend.app.services.stationary_combustion_extractor import is_sum_label  # it imports a lot
    for row in rows[last + 1:]:
        if row.hidden:
            continue
        if row.sheet != rows[last].sheet:
            break
        words = _words(row)
        # what the readers leave out as a total is one here too: its first words say so, or it has none
        labelled = is_sum_label(next((c.text.strip() for c in row.cells if c.text.strip() and _amount(c.text) is None), ""))
        if words and not labelled and not _TOTAL.search(words) and not _PART.search(words):
            under = False
            continue
        mine = [(c, n) for c in row.cells if (n := _amount(c.text)) is not None and _in_column(c, cells)]
        if (_OTHER.search(words) and not labelled) or len(mine) != 1:
            continue
        cell, number = mine[0]
        named = _names(row, cell, column)
        off = abs(number - added)
        if off <= rounding([*numbers.values(), number]):
            if not column.years or all(y in column.years for t in words.lower().split() if (y := _year_of(t))):
                equal.append((named is None, off, row.index, (row, cell)))
        elif words and under and row.index - last <= NEAR and (row.sheet_row or 0) - (rows[last].sheet_row or 0) <= NEAR and not _PART.search(words) \
                and named is not None and (not parted or named & _WHOLE) and _places(number) <= max(map(_places, numbers.values())) \
                and not (between and abs(number - group) <= rounding([*numbers.values(), number])):
            near.append((row, cell))
    if equal:
        return (*min(equal, key=lambda e: e[:3])[3], False)
    return (*near[0], True) if len(near) == 1 else None


def _units(figures: Sequence[dict[str, Any]], items: Sequence[dict[str, Any]]) -> frozenset[str]:
    """The units the figures are printed in."""

    of_record = {i.get("record_index"): i.get("raw_value") for i in items if i.get("field_name") == UNIT and i.get("raw_value")}
    words = [(of_record.get(i.get("record_index")) if i.get("field_name") == QUANTITY else bill_alternate.printed_unit(i)) or i.get("unit")
             for i in figures]
    return frozenset(str(fuel_units.unit_named(str(w), thermal=True)) for w in words)


def _years(figures: Sequence[dict[str, Any]], items: Sequence[dict[str, Any]]) -> frozenset[str]:
    """The year each figure was used in. A document prepared in January for the year before is not of that January: the
    day it was written or is due counts only for a figure that has no other date."""

    used: dict[Any, str] = {}
    written: dict[Any, str] = {}
    for item in items:
        if day := _DAY.match(str(item.get("normalized_value") or "")):
            ends = written if item.get("field_name") in _WRITTEN else used
            ends[item.get("record_index")] = max(ends.get(item.get("record_index"), ""), day.group(1))
    return frozenset(used.get(at) or written.get(at, "") for at in (i.get("record_index") for i in figures)) - {""}


def noted(result: dict[str, Any], parser_output: dict[str, Any], why: list[str] | None = None) -> dict[str, Any]:
    """The read's result with the printed total kept on the first figure of each column that has one. The values and
    their order do not change. ``why``: given a list, it is told why a column has none."""

    try:
        return _noted(result, parser_output, why if why is not None else [])
    except Exception as exc:  # noqa: BLE001 - a total that cannot be found is a record as before, never a failed read
        log.warning("printed total not looked for: %s", type(exc).__name__)
        if why is not None:
            why.append("finder_failed")
        return result


def _noted(result: dict[str, Any], parser_output: dict[str, Any], why: list[str]) -> dict[str, Any]:
    from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

    items = [i for i in result.get("items") or [] if isinstance(i, dict)]
    figures = {name: [i for i in items if i.get("field_name") == name and i.get("normalized_value") is not None]
               for name in FIELDS}
    if not any(len(found) > 1 for found in figures.values()):
        why.append("no_repeated_figure")
        return result
    extractor = StationaryCombustionExtractor()
    rows = extractor._rows(parser_output)
    by_block: dict[str, list[tuple[Any, Any]]] = {}
    for row in rows:
        for cell in row.cells:
            by_block.setdefault(str(cell.block_id), []).append((row, cell))
    document_id = str(items[0].get("document_id") or "")

    def reference_of(row: Any, cell: Any) -> dict[str, Any]:
        return _reference(extractor, parser_output, row, cell, document_id)

    kept: dict[int, dict[str, Any]] = {}
    for found in figures.values():
        if len({i.get("record_index") for i in found}) != len(found) or len(found) < 2:
            if found:
                why.append("figures_not_one_a_record")
            continue
        cells = [_cell_of(i, by_block, reference_of) for i in found]
        if any(c is None for c in cells):
            why.append("value_not_located")
            continue
        total = _find(rows, Column([c for c in cells if c is not None], _units(found, items), _years(found, items)))
        if total is not None:
            row, cell, differs = total
            kept[id(found[0])] = {"number": f"{_amount(cell.text)}", **reference_of(row, cell), **({DIFFERS: True} if differs else {})}
        else:
            why.append("no_total_row")
    if not kept:
        return result
    return {**result, "items": [
        {**i, "source_reference": {**(i.get("source_reference") or {}), KEY: kept[id(i)]}} if id(i) in kept else i
        for i in result.get("items") or []]}
