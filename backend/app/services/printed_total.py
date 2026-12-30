"""PRO-161: the total a table prints under the figures a record adds up.

Every reader leaves a table's total row out, so nothing is counted twice, and the record adds up the rows itself. This
module finds that row again, once the values are read, and keeps only where its figure is and what it says
(``KEY`` on the first of the figures' source references). It is never a record and never added to anything: the record
points at it when it is the sum (``document_record`` route), and says so in a sentence when it is not.

It works from the document's rows and the places the values were read at, so it is the same for every reader (rules or
AI, spreadsheet, CSV, Word or PDF). It keeps nothing when unsure: the figures are not all in one column, two totals
could be meant, or the column of the total is not certain.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from backend.app.services.printed_values import QUANTITY, SECOND, number_of

log = logging.getLogger(__name__)

KEY = "printed_total"
FIELDS = (QUANTITY, SECOND)
NEAR = 3  # a total that is not the sum is only taken for the table's own this many rows under its last figure

_TOTAL = re.compile(r"\btotals?\b", re.IGNORECASE)
_PART = re.compile(r"\bsub[- ]?totals?\b", re.IGNORECASE)
_OTHER = re.compile(r"\b(?:prior|previous|last|ytd|to date|budget\w*|average|avg|estimated|forecast\w*|target)\b", re.IGNORECASE)
_AMOUNT = re.compile(r"^(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?:\s+[A-Za-z][A-Za-z³. ]*)?$")  # "43,067", "43,067 therms"


def _amount(text: Any) -> Decimal | None:
    found = _AMOUNT.match(" ".join(str(text or "").split()))
    return number_of(found.group(1)) if found else None


def rounding(numbers: Sequence[Decimal]) -> Decimal:
    """Half of the last place the coarsest of these numbers is printed to."""

    places = min(max(0, -int(n.as_tuple().exponent)) for n in numbers)
    return Decimal(1).scaleb(-places) / 2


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


def _find(rows: Sequence[Any], cells: list[tuple[Any, Any]]) -> tuple[Any, Any] | None:
    places = {(row.sheet, bool(cell.box), None if cell.box else cell.column if cell.column is not None else ("part", cell.part))
              for row, cell in cells}
    if len(places) != 1:
        return None
    column = [cell for _, cell in cells]
    numbers = [n for _, cell in cells if (n := _amount(cell.text)) is not None]
    added, used = sum(numbers, Decimal(0)), {row.index for row, _ in cells}
    first, last = min(used), max(used)
    equal, near = [], []
    for row in rows[first + 1:]:
        if row.index in used or row.hidden or row.sheet != rows[first].sheet:
            continue
        words = " ".join(c.text for c in row.cells if _amount(c.text) is None)
        if not _TOTAL.search(words) and not _PART.search(words) or _OTHER.search(words):
            continue
        mine = [(c, n) for c in row.cells if (n := _amount(c.text)) is not None and _in_column(c, column)]
        if len(mine) != 1:
            continue
        cell, number = mine[0]
        if row.index > last and abs(number - added) <= rounding([*numbers, number]):
            equal.append((row, cell))
        elif 0 < row.index - last <= NEAR and not _PART.search(words):
            near.append((row, cell))
    if equal:
        return equal[0]
    return near[0] if len(near) == 1 else None


def noted(result: dict[str, Any], parser_output: dict[str, Any]) -> dict[str, Any]:
    """The read's result with the printed total kept on the first figure of each column that has one. The values and
    their order do not change."""

    try:
        return _noted(result, parser_output)
    except Exception as exc:  # noqa: BLE001 - a total that cannot be found is a record as before, never a failed read
        log.warning("printed total not looked for: %s", type(exc).__name__)
        return result


def _noted(result: dict[str, Any], parser_output: dict[str, Any]) -> dict[str, Any]:
    from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

    items = [i for i in result.get("items") or [] if isinstance(i, dict)]
    figures = {name: [i for i in items if i.get("field_name") == name and i.get("normalized_value") is not None]
               for name in FIELDS}
    if not any(len(found) > 1 for found in figures.values()):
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
            continue
        cells = [_cell_of(i, by_block, reference_of) for i in found]
        if any(c is None for c in cells):
            continue
        total = _find(rows, [c for c in cells if c is not None])
        if total is not None:
            kept[id(found[0])] = {"number": f"{_amount(total[1].text)}", **reference_of(*total)}
    if not kept:
        return result
    return {**result, "items": [
        {**i, "source_reference": {**(i.get("source_reference") or {}), KEY: kept[id(i)]}} if id(i) in kept else i
        for i in result.get("items") or []]}
