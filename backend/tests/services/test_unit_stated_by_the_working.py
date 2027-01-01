"""Flag 234: a bill that prints both units and its conversion between them, where the arithmetic works out, states the
unit of the figure it comes to. Everything else is asked about. Every fixture is made-up text."""

from __future__ import annotations

import pytest

from backend.app.services import bill_notes
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.test_silent_errors import _by_field, _text_output, fuel_targets  # noqa: F401 - a fixture

HEAD = """Harbor Gas
Account Number: 550-1200-7710
Service period: 01/01/2025 - 01/31/2025
Natural gas
"""
WORKING = "2,380 CCF x 1.0250 therms per CCF = 2,440 therms, rounded to the nearest whole therm."


def flagged(body: str, targets: list[dict]) -> tuple[str, bool, bool]:
    fields = _by_field(StationaryCombustionExtractor().extract(_text_output(HEAD + body), targets, "EV-1").candidates)
    quantity, unit = fields["activity_quantity"], fields["activity_unit"]
    return (quantity["raw_value"], bill_notes.UNIT_AMBIGUOUS_FLAG in quantity["validation_flags"],
            bill_notes.UNIT_AMBIGUOUS_FLAG in unit["validation_flags"])


def test_both_units_and_a_working_that_comes_out_are_trusted(fuel_targets: list[dict]) -> None:  # noqa: F811
    assert flagged(f"Total usage: 2,440 therms\n{WORKING}\n", fuel_targets) == ("2,440", False, False)


@pytest.mark.parametrize(("body", "read"), [
    # one unit only
    ("Total usage: 2,440 therms\nHeat content: 1.0250 therms per CCF\n", "2,440"),
    # two units that do not work out
    ("Total usage: 2,440 therms\n2,380 CCF x 1.0370 therms per CCF = 2,440 therms\n", "2,440"),
    # the factor, or its working, is another meter's
    ("Total usage: 2,440 therms\nMeter B: 500 CCF x 1.0300 therms per CCF = 515 therms\n", "2,440"),
    ("Total usage: 2,440 therms\nMeter B heat content: 1.0250 therms per CCF\n", "2,440"),
    # a working that does not give the factor its units
    ("Total usage: 2,440 therms\nTherm conversion: 2,380 CCF × 1.0250 = 2,440 therms\n", "2,440"),
    # the figure the working starts from: which one counts
    ("Gas used: 2,380 CCF\n" + WORKING + "\n", "2,380"),
    # the same number read in another unit
    (f"Total usage: 2,440 CCF\n{WORKING}\n", "2,440"),
])
def test_anything_less_is_asked_about(fuel_targets: list[dict], body: str, read: str) -> None:  # noqa: F811
    assert flagged(body, fuel_targets) == (read, True, True)
