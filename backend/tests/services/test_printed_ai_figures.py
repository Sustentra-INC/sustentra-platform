"""PRO-184: a figure Sustentra's AI read from "27 905 therms" is shown as printed, and highlighted in the usage column.
Made-up figures."""

from __future__ import annotations

from backend.app.services import ai_first_extraction as ai
from backend.app.services import document_record as rec
from backend.app.services.ai_locator import DocumentLine
from backend.tests.added_values_support import item


def test_a_space_grouped_figure_is_shown_as_printed_and_stored_as_before() -> None:
    quantity = item("activity_quantity", 3141.6, "MMBtu", flags=["unit_converted"])
    quantity["raw_value"] = "31 416"
    unit = item("activity_unit", "MMBtu", None)
    unit["raw_value"] = "therm"
    (rows, _totals) = rec.as_printed([quantity, unit], [], rec.STATIONARY)
    assert [(n, p.value, p.unit, p.number, p.printed_unit) for n, p in rows] == [
        ("quantity", 3141.6, "MMBtu", "31,416", "therms")]


def _line(alias: str, text: str, x: float, y: float) -> DocumentLine:
    return DocumentLine(alias, text, 1, alias,
                        {"page_number": 1, "bounding_box": {"x": x, "y": y, "width": 0.1, "height": 0.01}})


CHARGE = _line("L3", "Distribution 31 416 therms @ 0.2150 $6,754.44", 0.1, 0.34)
HEADING = _line("L1", "Therms used", 0.5, 0.30)
CELL = _line("L2", "31 416", 0.51, 0.32)


def _chosen(*lines: DocumentLine) -> DocumentLine | None:
    return ai.usage_column_line(CHARGE, 31416.0, "therm", [*lines, CHARGE], False)


def test_the_usage_column_is_chosen_over_the_charge_line() -> None:
    assert _chosen(HEADING, CELL) is CELL


def test_the_cited_line_stays_when_in_doubt() -> None:
    assert _chosen(HEADING, CELL, _line("L4", "31 416", 0.52, 0.33)) is None  # two cells
    assert _chosen(_line("T", "Usage history", 0.5, 0.29), HEADING, CELL) is None
    assert _chosen(_line("H", "CCF used", 0.5, 0.30), CELL) is None  # another unit
    assert _chosen(_line("H", "Daily therms", 0.5, 0.30), CELL) is None
    assert _chosen(_line("H", "Used", 0.5, 0.30), CELL) is None
    assert _chosen(_line("H", "Therms used", 0.5, 0.10), _line("C", "31 416", 0.51, 0.12)) is None  # another table
    assert _chosen(CELL) is None
