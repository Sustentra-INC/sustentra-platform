"""A company workbook as a grid of cells: sheet, row, column, the text Excel saved and, when it is one, its number.

Built from the document's own parser output (``text_blocks`` with their ``source_references``: one block per cell,
``sheet_name`` and ``cell_or_range``), so the cells and their numbering are the parser's, the same as the source pane
and the open-at-cell reader use. Hidden sheets the parser lists are left out. Pure: no I/O.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.app.services.company_column.about import norm

_A1 = re.compile(r"\$?([A-Za-z]{1,3})\$?([0-9]{1,7})")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:,\d{3})*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def column_letters(column: int) -> str:
    """1 -> "A", 27 -> "AA"."""

    letters = ""
    number = column
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_a1(cell: str) -> tuple[int, int] | None:
    """``"B12"`` -> (12, 2): row and 1-based column; None when it is not one cell in A1 notation."""

    match = _A1.fullmatch(cell.strip()) if isinstance(cell, str) else None
    if match is None:
        return None
    column = 0
    for letter in match.group(1).upper():
        column = column * 26 + ord(letter) - 64
    return int(match.group(2)), column


def a1(row: int, column: int) -> str:
    return f"{column_letters(column)}{row}"


def number_of(text: Any) -> float | None:
    """The number a cell holds, as the parser wrote it ("15199.58", "4.35003e-05", "1,234.5"); None for text, a
    boolean, a blank, NaN or infinity."""

    if isinstance(text, bool) or text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if math.isfinite(float(text)) else None
    raw = str(text).strip()
    if not _NUMBER.fullmatch(raw):
        return None
    try:
        value = float(raw.replace(",", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


@dataclass(frozen=True, slots=True)
class Cell:
    sheet: str
    row: int
    column: int  # 1-based
    text: str
    number: float | None

    @property
    def ref(self) -> str:
        return a1(self.row, self.column)


# --- which basis a heat content is on ------------------------------------------------------------------------------
# Recognising every wording of a note failed; so any mention of a lower (net) basis anywhere in the workbook counts, and a
# heat content is a higher one only where its own header or row says so, or nothing mentions the other.
_NOT_USE = r"(?![\s-]*(?:sul(?:f|ph)ur|usage|use|consum|quantity|volume|gallons?|therms?|amount))"
_AFTER_HEAT = (r"(?<![a-z])(?:heat|heating|calorific)(?:[\s-]+(?:content|value)s?)?(?:\s*\([^()]*\))?"
               r"[\s,;:|=(\[-]+(?:(?:is|are)\s+)?(?:all\s+)?(?:on\s+(?:a\s+|an\s+)?)?")
_LOWER_MENTION = re.compile(
    r"(?<![a-z])(?:l\.?h\.?v|n\.?c\.?v)\.?s?(?![a-z])"
    r"|(?<![a-z])lcv(?![a-z])(?![\s-]*(?:fleet|vans?|vehicles?|trucks?))"
    r"|(?<![a-z])(?:lower|low|inferior|net)[\s)_/-]*(?:heat|heating|calorific)"
    r"|(?<![a-z])(?:lower|low|net)[\s-]+(?:cv(?![a-z])|(?:value\s+)?basis)"
    r"|(?<![a-z])basis\W+(?:is\W+)?(?:net|lower|low)(?![a-z])"
    r"|(?<![a-z])(?:not|non|rather than|instead of)[\s-]+(?:the\s+)?(?:hhv|higher|gross (?:heat|calorific))"
    "|" + _AFTER_HEAT + r"(?:net|lower|low|inferior)(?![a-z])" + _NOT_USE)
_HIGHER_SAID = re.compile(
    r"(?<![a-z])(?:hhv|gcv)s?(?![a-z])"
    r"|(?<![a-z])(?:high|higher|gross)[\s)_-]*(?:heat|heating|calorific|cv(?![a-z]))(?![\s-]*(?:fuel )?oil)"
    "|" + _AFTER_HEAT + r"(?:higher|high|gross)(?![a-z])" + _NOT_USE)


def says_lower_basis(text: str) -> bool:
    return _LOWER_MENTION.search(norm(text)) is not None


def says_higher_basis(text: str) -> bool:
    return _HIGHER_SAID.search(norm(text)) is not None


@dataclass
class Grid:
    sheets: list[str] = field(default_factory=list)  # in workbook order
    cells: dict[str, dict[int, dict[int, Cell]]] = field(default_factory=dict)  # sheet -> row -> column -> cell
    document_id: str | None = None
    unseen: list[str] = field(default_factory=list)  # texts and names of the sheets not read as cells (hidden)
    partial: bool = False  # the workbook was read in part
    _lower: bool | None = None
    _rows: dict[str, list[int]] = field(default_factory=dict, repr=False)  # sheet -> its rows in order, until one is added

    def add(self, sheet: str, row: int, column: int, text: str) -> None:
        if sheet not in self.cells:
            self.cells[sheet] = {}
            self.sheets.append(sheet)
        self._rows.pop(sheet, None)
        self._lower = None
        self.cells[sheet].setdefault(row, {})[column] = Cell(sheet, row, column, text, number_of(text))

    def get(self, sheet: str, row: int, column: int) -> Cell | None:
        return self.cells.get(sheet, {}).get(row, {}).get(column)

    def at(self, sheet: str, ref: str) -> Cell | None:
        place = parse_a1(ref)
        return self.get(sheet, *place) if place else None

    def rows(self, sheet: str) -> list[int]:
        if sheet not in self._rows:
            self._rows[sheet] = sorted(self.cells.get(sheet, {}))
        return self._rows[sheet]

    def row(self, sheet: str, row: int) -> list[Cell]:
        return [c for _, c in sorted(self.cells.get(sheet, {}).get(row, {}).items())]

    def all_cells(self) -> Iterator[Cell]:
        for sheet in self.sheets:
            for row in self.rows(sheet):
                yield from self.row(sheet, row)

    def mentions_lower(self) -> bool:
        """Anything anywhere in the workbook mentions a lower or net basis, or part of it could not be read."""

        if self._lower is None:
            texts = [*self.sheets, *self.unseen]
            for sheet in self.sheets:
                for row in self.rows(sheet):
                    cells = [c.text for c in self.row(sheet, row)]
                    texts += cells
                    if len(cells) == 2:  # "Heating value | Net"
                        texts.append(" ".join(cells))
                    elif any("basis" in c.casefold() for c in cells):
                        texts.append(" | ".join(cells))
            self._lower = self.partial or any(says_lower_basis(t) for t in texts)
        return self._lower

    def size(self) -> int:
        return sum(len(cols) for rows in self.cells.values() for cols in rows.values())


def from_parser_output(parser_output: Mapping[str, Any]) -> Grid:
    """The workbook's cells from a parser output. Blocks that are not one cell of a named sheet are skipped."""

    hidden = {str(s) for s in parser_output.get("hidden_sheets") or []}
    references = {r.get("source_reference_id"): r for r in parser_output.get("source_references") or []
                  if isinstance(r, Mapping)}
    grid = Grid(document_id=str(parser_output.get("document_id") or "") or None)
    for block in parser_output.get("text_blocks") or []:
        if not isinstance(block, Mapping):
            continue
        reference = references.get(block.get("source_reference_id")) or {}
        sheet = reference.get("sheet_name")
        place = parse_a1(str(reference.get("cell_or_range") or ""))
        text = " ".join(str(block.get("text") or "").split())
        if str(sheet) in hidden and text:
            grid.unseen += [str(sheet), text]
        if not sheet or place is None or not text or str(sheet) in hidden:
            continue
        grid.add(str(sheet), place[0], place[1], text)
    grid.partial = any(isinstance(w, Mapping) and w.get("code") == "workbook_truncated"
                       for w in parser_output.get("warnings") or [])
    return grid
