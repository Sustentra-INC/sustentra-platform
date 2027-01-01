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


CHARGE = _line("L3", "Distribution 31 416 therms @ 0.2150 $6,754.44", 0.1, 0.6)
HEADING = _line("L1", "Therms used", 0.5, 0.3)
CELL = _line("L2", "31 416", 0.51, 0.32)


def test_the_usage_column_is_chosen_over_the_charge_line() -> None:
    assert ai.usage_column_line(CHARGE, 31416.0, [HEADING, CELL, CHARGE], False) is CELL


def test_the_cited_line_stays_without_one_plain_usage_cell() -> None:
    twice = _line("L4", "31 416", 0.52, 0.34)
    history = _line("L1", "Usage history therms", 0.5, 0.3)
    assert ai.usage_column_line(CHARGE, 31416.0, [HEADING, CELL, twice, CHARGE], False) is None
    assert ai.usage_column_line(CHARGE, 31416.0, [history, CELL, CHARGE], False) is None
    assert ai.usage_column_line(CHARGE, 31416.0, [CELL, CHARGE], False) is None
    assert ai.usage_column_line(CELL, 31416.0, [HEADING, CELL, CHARGE], False) is None
