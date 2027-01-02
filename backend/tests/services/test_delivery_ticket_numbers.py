"""PRO-191: a driver, truck, operator or tank number on a delivery ticket is never the gallons (made-up data)."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import CANONICAL_TYPE_ID as MOBILE_ID
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor

READERS = [(StationaryCombustionExtractor, CANONICAL_TYPE_ID), (MobileCombustionExtractor, MOBILE_ID)]
HEAD = ["Maple Fork Fuel Co (made up)", "Delivery Ticket", "Date: 2024-02-06", "Product: Diesel"]


def _gallons(tmp_path: Path, reader: type, type_id: str, lines: list) -> set:
    document = pymupdf.open()
    page = document.new_page()
    for i, line in enumerate(HEAD + lines):
        for left, text in ([(50, line)] if isinstance(line, str) else line):
            page.insert_text((left, 50 + 16 * i), text, fontsize=9)
    path = tmp_path / "ticket.pdf"
    document.save(path)
    parsed = ParserService().parse_document(str(path), "D", "R")
    out = reader().extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(type_id), "EV")
    return {c["normalized_value"] for c in out.candidates if c["field_name"] == "activity_quantity"}


@pytest.mark.parametrize(("reader", "type_id"), READERS)
@pytest.mark.parametrize("lines", [
    ["Driver: 417"], ["Driver", "417"], [[(50, "Gallons"), (200, "Driver 417")]], ["Gallons delivered", "Driver 417"],
    ["Operator", "88", "Gallons", "Tank 2"], ["Gallons", "Driver", "417"], ["Gallons", "Driver No. 417"],
    ["Gallons delivered", "Tank 2"], [[(50, "Gallons"), (150, "Driver:"), (250, "417")]],
    [[(50, "Gallons"), (200, "Driver")], [(200, "417")]], ["Driver 417", "Gallons: ______", "Truck 22"],
])
def test_a_persons_or_equipments_number_is_never_the_gallons(
        tmp_path: Path, reader: type, type_id: str, lines: list) -> None:
    assert _gallons(tmp_path, reader, type_id, lines) <= {None}


@pytest.mark.parametrize(("reader", "type_id"), READERS)
@pytest.mark.parametrize("lines", [
    [[(50, "Driver"), (150, "Truck"), (250, "Gallons")], [(50, "417"), (150, "22"), (250, "250.0")]],
])
def test_the_gallons_beside_a_drivers_number_are_still_read(
        tmp_path: Path, reader: type, type_id: str, lines: list) -> None:
    assert _gallons(tmp_path, reader, type_id, lines) == {250}
