"""Flag 234: a bill that prints both units and its conversion between them, where the arithmetic works out, states the
unit of the figure it comes to. Everything else is asked about. Every fixture is made-up text."""

from __future__ import annotations

from pathlib import Path

import fitz
import pytest

from backend.app.adapters.parsers.pdf_parser import PdfParser
from backend.app.services import bill_notes
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.test_silent_errors import _by_field, _text_output, fuel_targets  # noqa: F401 - a fixture

HEAD = """Harbor Gas
Account Number: 550-1200-7710
Service period: 01/01/2025 - 01/31/2025
Natural gas
Year to date billed: $12,480.55
"""
WORKING = "2,380 CCF x 1.0250 therms per CCF = 2,440 therms, rounded to the nearest whole therm."


def flagged(body: str, targets: list[dict]) -> tuple[str, bool, bool]:
    fields = _by_field(StationaryCombustionExtractor().extract(_text_output(HEAD + body), targets, "EV-1").candidates)
    quantity, unit = fields["activity_quantity"], fields["activity_unit"]
    return (quantity["raw_value"], bill_notes.UNIT_AMBIGUOUS_FLAG in quantity["validation_flags"],
            bill_notes.UNIT_AMBIGUOUS_FLAG in unit["validation_flags"])


UNSETTLED = HEAD.replace("Year to date billed: $12,480.55\n", "")


@pytest.mark.parametrize("body", [
    # a heat content ten times too high, and ten times too low
    "Total usage: 1,037 MMBtu\n1,000 CCF x 1.037 MMBtu per CCF = 1,037 MMBtu\n",
    "Total usage: 1,037 therms\n1,000 Mcf x 1.037 therms per Mcf = 1,037 therms\n",
    # numbers that read two ways, on a document that shows nowhere how it writes thousands
    "Total usage: 2.440 therms\n2.380 CCF x 1.0250 therms per CCF = 2.440 therms\n",
    "Total usage: 2,440 therms\n" + WORKING + "\n",
])
def test_an_impossible_heat_content_or_a_number_read_two_ways_is_asked_about(
        fuel_targets: list[dict], body: str) -> None:  # noqa: F811
    fields = _by_field(StationaryCombustionExtractor().extract(_text_output(UNSETTLED + body), fuel_targets, "EV-1").candidates)
    for name in ("activity_quantity", "activity_unit"):
        assert bill_notes.UNIT_AMBIGUOUS_FLAG in fields[name]["validation_flags"]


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


@pytest.mark.parametrize(("factor", "asked"), [("1.0370", False), ("1.1370", True)])
def test_a_meter_table_with_the_working_printed_under_it(
        tmp_path: Path, fuel_targets: list[dict], factor: str, asked: bool) -> None:  # noqa: F811
    pdf = fitz.open()
    page = pdf.new_page()
    for row, cells in enumerate((
            ["Harbor Gas - Natural gas bill"], ["Service period: 01/03/2025 - 02/02/2025"],
            ["Meter", "CCF used", "Heat factor", "Therms billed"], ["G-7741", "9,432", factor, "9,781"],
            [f"9,432 CCF x {factor} therms per CCF = 9,781 therms, rounded to the nearest whole therm."],
            ["Current charges $6,664.94"])):
        for column, text in enumerate(cells):
            page.insert_text((50 + 120 * column, 60 + 16 * row), text, fontsize=9)
    pdf.save(tmp_path / "gas.pdf")
    parsed = PdfParser().parse(tmp_path / "gas.pdf", "DOC-1", "RUN-1")
    fields = _by_field(StationaryCombustionExtractor().extract(parsed, fuel_targets, "EV-1").candidates)
    assert fields["activity_quantity"]["raw_value"] == "9,781"
    for name in ("activity_quantity", "activity_unit"):
        assert (bill_notes.UNIT_AMBIGUOUS_FLAG in fields[name]["validation_flags"]) is asked
