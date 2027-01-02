"""Whether a figure Sustentra's AI read is stated in thousands or millions: the readers' rule (``scale_marks``) on the page
around the place its quote is printed, and on the quote and unit alone where the page does not show it.

The AI may have multiplied the figure already, so its number is always compared with the printed one: a figure is
multiplied from the printed number, once, or kept as printed and held (``unit_ambiguous``)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from backend.app.services import printed_numbers as pn
from backend.app.services import scale_marks
from backend.app.services.ai_locator import DocumentLine
from backend.app.services.scale_marks import Mark, Scales

APPLIED = (100, 1_000, 10_000, 100_000, 1_000_000)  # what the AI may have multiplied a printed figure by


@dataclass(frozen=True)
class Said:
    """One quantity as the AI gave it, its scale words apart."""

    value: str  # without a mark ("1,250" of "1,250k")
    unit: str  # without a mark ("therms" of "'000 therms")
    marks: tuple[Mark, ...] = ()  # the marks of the value and the unit
    quoted: tuple[Mark, ...] = ()  # the marks of the quote
    applied: int = 1  # what the AI multiplied the printed figure by
    printed: bool = False  # ``value`` is a figure of the quote


def _strong(marks: Sequence[Mark]) -> list[Mark]:
    return [m for m in marks if not m.weak and not m.defines and not m.heading_only]


def _printed(figure: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\d.,]){re.escape(figure)}(?!\d|[.,]\d)")


class PageScales:
    """The scale marks of one document, for the figures the AI read on it."""

    def __init__(self, parser_output: Mapping[str, Any], thermal: bool = False) -> None:
        from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor as Reader

        self.thermal = thermal
        rows = scale_marks.reading_rows(Reader()._rows(dict(parser_output)), Reader._assign_columns, thermal=thermal)
        self.scales: Scales | None = next((row.scales[0] for row in rows if row.scales), None)
        self.speaks = self.scales is not None and self.scales.speaks()

    def said(self, value: str, unit: str, quote: str, decimal_comma: bool | None) -> Said:
        """The AI's figure and unit without their marks, and how its number stands to the one it quotes."""

        on_value = [m for m in scale_marks.marks_in(value, self.thermal) if m.beside is not None]
        on_unit = [m for m in scale_marks.marks_in(unit, self.thermal) if not m.defines]
        plain = scale_marks.without(value, on_value) if on_value else value
        quoted = _strong(scale_marks.marks_in(quote, self.thermal))
        if scale_marks.about_another_subject(quote):
            quoted = []
        number = pn.read_number(plain, decimal_comma)
        figures = {float(n): token for token in pn.tokens(quote) if (n := pn.read_number(token, decimal_comma)) is not None}
        printed = number is not None and float(number) in figures
        applied = 1
        if number is not None and not printed and (self.speaks or on_value or on_unit or quoted):
            by = [(n, token) for token_n, token in figures.items() for n in APPLIED
                  if token_n and math.isclose(float(number), token_n * n, rel_tol=1e-9)]
            if len(by) == 1:
                (applied, plain), printed = by[0], True
        return Said(plain, scale_marks.without(unit, on_unit) if on_unit else unit, tuple([*on_value, *on_unit]),
                    tuple(quoted), applied, printed)

    @staticmethod
    def cited(alias: str, figure: str, lines: Sequence[DocumentLine]) -> list[DocumentLine]:
        """The line the AI cites, when the figure is printed on it: its quote alone was too short to prove a place, and
        the reading stays flagged for that, but the scale is the one of this line."""

        return [x for x in lines if x.alias == alias.strip() and _printed(figure).search(x.text)][:1]

    def _at(self, line: DocumentLine, figure: str, unit: str) -> int | None:
        """What the page multiplies a figure printed on ``line`` by (None: not clear)."""

        if self.scales is None:
            return 1
        reference = str(line.source_reference.get("source_reference_id") or "")
        plain = re.sub(r"[, ]", "", figure)
        holds = _printed(figure)
        cells = [(at, cell) for at, one in enumerate(self.scales.lines) for cell in one.cells
                 if (cell.block_id == line.block_id or (reference and cell.source_reference_id == reference))
                 and holds.search(cell.text)]
        found = {scale_marks.settle(*self.scales.of(at, cell, (), None, plain, unit), unit) for at, cell in cells}
        if not found:
            return None if self.speaks else 1
        return found.pop() if len(found) == 1 else None

    def factor(self, said: Said, unit: str, lines: Sequence[DocumentLine]) -> int | None:
        """What the printed figure is multiplied by, or None when it waits for a person. ``unit``: canonical; ``lines``:
        where the figure is printed (none: its quote is not on the page's text)."""

        own = [m for m in said.marks if not m.restates(unit)]
        if lines:
            page = {self._at(line, said.value, unit) for line in lines}
            factor = page.pop() if len(page) == 1 else None
            if own and scale_marks.settle(own, (), unit) != factor:
                return None  # the AI's unit says a scale the page does not show there, or another one
        else:
            marks = [*own, *(m for m in said.quoted if not m.restates(unit))]
            if self.speaks:
                return None  # the page has a scale somewhere, and this figure has no place on it
            if not marks:
                return 1
            if len({(m.factor, m.of or unit) for m in marks}) != 1 or not said.printed:
                return None
            factor = scale_marks.settle(marks[:1], (), unit)
        return factor if factor is None or said.applied in (1, factor) else None


def multiplied(number: float, factor: int) -> tuple[str, float]:
    """A printed number times its scale: (as the readers write it, its number)."""

    value = Decimal(repr(number)) * factor
    return f"{value.normalize():f}", float(value)
