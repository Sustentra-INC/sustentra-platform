"""Flag 179: a UK (imperial) gallon is not a US gallon; it is left without a unit, so nothing is calculated."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from backend.app.domain import fuel_units
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor

IMPERIAL = ["gal UK", "UK gal", "UK gallons", "Imperial gallons", "imp gal", "gallons (UK)", "gal (Imp.)", "U.K. gallons"]


@pytest.mark.parametrize("unit", IMPERIAL)
def test_it_is_no_unit_we_hold(unit: str) -> None:
    assert fuel_units.canonical_unit(unit) is None and fuel_units.find_unit(f"500 {unit}") is None


@pytest.mark.parametrize("unit", ["gal", "US gallons", "gallons", "gal used", "Gallons (US)", "gallons to UKPN depot"])
def test_other_gallons_stay_gallons(unit: str) -> None:
    assert fuel_units.find_unit(unit) == "gal"


@pytest.mark.parametrize("layout", ["header", "unit column", "in the cell"])
@pytest.mark.parametrize("unit", ["gal UK", "Imperial gallons"])
def test_the_reader_gives_it_no_unit(tmp_path: Path, layout: str, unit: str) -> None:
    rows = {"header": [["Date", "Fuel", f"Quantity ({unit})"], ["2025-01-02", "Diesel", 500]],
            "unit column": [["Date", "Fuel", "Quantity", "Unit"], ["2025-01-02", "Diesel", 500, unit]],
            "in the cell": [["Date", "Fuel", "Quantity"], ["2025-01-02", "Diesel", f"500 {unit}"]]}[layout]
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "log.xlsx"
    book.save(path)
    out = StationaryCombustionExtractor().extract(
        ParserService().parse_document(str(path), "D", "R"),
        ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    assert [c.get("unit") for c in out.candidates if c["field_name"] == "activity_quantity"] in ([None], [])
    assert not [c for c in out.candidates if c["field_name"] == "activity_unit" and c["normalized_value"] == "gal"]
