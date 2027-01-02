"""A "Prepared for", "Bill to", "Customer" or "Sold to" line names the customer, never the supplier (made-up data)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor


def _suppliers(tmp_path: Path, cover: str, title: str | None = None) -> set:
    book = openpyxl.Workbook()
    book.active.title = "Cover"
    for line in ("Natural gas usage workbook (fictional), calendar year 2024", cover, "See the Monthly usage sheet"):
        book.active.append([line])
    sheet = book.create_sheet("Monthly usage")
    if title:
        sheet.append([title])
    sheet.append(["Customer name", "Juniper Ridge Foods LLC"])
    sheet.append(["Account number", "BH-1001"])
    sheet.append(["Month", "Usage (therms)"])
    sheet.append(["2024-01", 100])
    sheet.append(["2024-02", 120])
    path = tmp_path / "gas.xlsx"
    book.save(path)
    parsed = ParserService().parse_document(str(path), "D", "R")
    out = StationaryCombustionExtractor().extract(
        parsed, ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    assert out.candidates
    return {c["normalized_value"] for c in out.candidates if c["field_name"] == "supplier_name"}


@pytest.mark.parametrize("cover", [
    "Prepared for Juniper Ridge Foods LLC", "Prepared for: Juniper Ridge Foods LLC", "Bill to Juniper Ridge Foods LLC",
    "Billed to - Juniper Ridge Foods LLC", "Sold to Juniper Ridge Foods LLC", "Customer: Juniper Ridge Foods LLC",
    "PREPARED FOR JUNIPER RIDGE FOODS LLC",
])
def test_the_customer_named_on_a_line_is_never_the_supplier(tmp_path: Path, cover: str) -> None:
    assert not {s for s in _suppliers(tmp_path, cover) if s and "juniper" in s.lower()}


@pytest.mark.parametrize("supplier", [
    "Customer Choice Energy Co", "Billtown Gas Company", "Soldotna Gas LLC", "Prepared Foods Fuel Co",
])
def test_a_supplier_whose_own_name_has_those_words_is_still_read(tmp_path: Path, supplier: str) -> None:
    assert _suppliers(tmp_path, supplier) == {supplier}
