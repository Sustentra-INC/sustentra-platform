"""PRO-188: small print on a plain gas bill ("receipt", "volume") does not make it a vehicle fuel record too."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from backend.app.services.classification_service import ClassificationService
from backend.app.services.parser_service import ParserService

BILL = ["Cedar Valley Gas (made up)", "Natural Gas Bill", "Account number: 4471-22",
        "Service period: 01/01/2024 - 01/31/2024", "Usage: 412 therms", "Amount due: $388.10"]


def _classified(tmp_path: Path, lines: list[str]) -> tuple[str, str | None]:
    document = pymupdf.open()
    page = document.new_page()
    for i, line in enumerate(lines):
        page.insert_text((50, 50 + 16 * i), line, fontsize=9)
    path = tmp_path / "scan.pdf"
    document.save(path)
    parsed = ParserService().parse_document(str(path), "D", "R")
    result = ClassificationService().classify(
        {"document_id": "D", "engagement_id": "E", "file_name": "scan_0042.pdf", "parser_output": parsed})
    return result["status"], result["primary_canonical_type_id"]


@pytest.mark.parametrize("small_print", [
    ["Glossary", "Receipt: payment we record on the day it arrives.", "Volume: the gas your meter measures in CCF."],
    ["Keep this receipt for your records. Volume charges vary.", "Fuel charge: the cost of gas we buy."],
    ["Your receipt shows fuel cost adjustment. Delivery volume and gallons equivalent."],
])
def test_a_plain_gas_bill_has_one_type(tmp_path: Path, small_print: list[str]) -> None:
    assert _classified(tmp_path, BILL + small_print) == ("classified", "CT-S1-FUELQTY")


@pytest.mark.parametrize("lines", [
    ["Fleet fuel receipt", "Pump 4  Unleaded gasoline", "Gallons: 12.4", "Vehicle: Truck 7  Odometer: 55210"],
    ["Quick Stop", "Receipt", "Diesel 22.1 gal @ 3.59", "Volume 22.1", "Thank you"],
])
def test_a_vehicle_fuel_receipt_stays_one(tmp_path: Path, lines: list[str]) -> None:
    assert _classified(tmp_path, lines) == ("classified", "CT-S1-MOBFUEL")
