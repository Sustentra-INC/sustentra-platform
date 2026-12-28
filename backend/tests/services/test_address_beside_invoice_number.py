"""A "Service location" column beside the bill's own numbers: the number is not the address. Invented bill."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.thermal_extractor import ThermalExtractor


@pytest.mark.parametrize("number", ["Invoice NH-77-1042", "Account 55-90817"])
def test_the_street_under_the_heading_is_the_address(tmp_path: Path, number: str) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    rows = [("Billed to", "Service location", number), ("Orrery Foundry Ltd", "Cedar Works", "Issued June 3, 2024"),
            ("9 Mint Street", "41 Dockside Road", ""), ("Akron, OH 44308", "Akron, OH 44311", "")]
    page.insert_text((60, 50), "Northwind District Steam")
    for n, row in enumerate(rows):
        for x, text in zip((60, 240, 420), row):
            if text:
                page.insert_text((x, 100 + 16 * n), text)
    page.insert_text((60, 220), "Steam usage: 412.5 MMBtu")
    path = tmp_path / "bill.pdf"
    pdf.save(path)
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S2-THERMAL")
    items = ThermalExtractor().extract(parsed, targets, "EV-1").candidates
    address = next(c for c in items if c["field_name"] == "service_address")["normalized_value"]
    assert str(address).startswith("41 Dockside Road")
