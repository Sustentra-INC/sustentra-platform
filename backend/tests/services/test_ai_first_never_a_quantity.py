"""The AI-first reading gets the rules' refusals: a figure that is a driver or tank number, a count of cylinders, a
gross or dry weight, or the last group of a spaced figure is never offered (made-up lines)."""

from __future__ import annotations

import pytest

from backend.app.services.ai_first_extraction import _is_never_a_quantity
from backend.app.services.ai_locator import DocumentLine


def _line(text: str, block: str = "b1") -> DocumentLine:
    return DocumentLine("L1", text, 1, block, {})


@pytest.mark.parametrize(("raw", "unit", "text"), [
    ("4411", "gal", "Driver # 4411"),
    ("12", "gal", "Tank No. 12"),
    ("8", "lb", "8 x 33 lb cylinders delivered"),
    ("6", "gal", "Cylinders exchanged: 6"),
    ("30.2", "short_ton", "Gross weight: 30.2 tons"),
    ("30.2", "short_ton", "30.2 tons gross"),
    ("22.1", "short_ton", "Dry basis: 22.1 tons"),
    ("905", "therm", "Billed: 27 905 therms"),
])
def test_refused(raw: str, unit: str, text: str) -> None:
    line = _line(text)
    assert _is_never_a_quantity(raw, unit, line, [line])


@pytest.mark.parametrize(("raw", "unit", "text"), [
    ("12.5", "short_ton", "Truck 101 12.5 tons"),
    ("500", "gal", "Tank: 500 gallons"),
    ("264", "lb", "Forklift cylinders: 264 lbs"),
    ("24.6", "short_ton", "Net weight: 24.6 tons (gross 40.0)"),
    ("1200", "therm", "Gross usage 1200 therms"),
    ("1,200", "therm", "Natural gas 1,200 therms $900"),
    ("500", "gal", "January 5 500 gallons"),
    ("4411", "gal", "Driver 4411 | 4411 gal"),
])
def test_kept(raw: str, unit: str, text: str) -> None:
    line = _line(text)
    assert not _is_never_a_quantity(raw, unit, line, [line])


@pytest.mark.parametrize(("header", "unit", "refused"), [
    ("Driver No", "gal", True), ("Cylinders", "gal", True), ("Gross tons", "short_ton", True),
    ("Dry tons", "short_ton", True), ("Net tons", "short_ton", False), ("Gallons", "gal", False),
])
def test_a_column_says_what_the_figure_is(header: str, unit: str, refused: bool) -> None:
    head, row = _line(f"Date | {header}", "h"), _line("2025-01-05 | 42", "r")
    assert _is_never_a_quantity("42", unit, row, [head, row]) is refused
