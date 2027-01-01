"""PRO-193: a renewable gas line on an invoice does not rename the other lines (made-up data)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import CANONICAL_TYPE_ID, StationaryCombustionExtractor


def _lines(tmp_path: Path, title: str, header: list[str], lines: list[list]) -> list[tuple]:
    book = openpyxl.Workbook()
    for row in [[title], header, *lines]:
        book.active.append(row)
    path = tmp_path / "invoice.xlsx"
    book.save(path)
    out = StationaryCombustionExtractor().extract(
        ParserService().parse_document(str(path), "D", "R"),
        ExtractionTargetService().get_targets_for_canonical_type(CANONICAL_TYPE_ID), "EV")
    records: dict[int, dict] = {}
    for c in out.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c["normalized_value"]
    return [(r["fuel_type"], r["activity_quantity"]) for r in records.values()]


@pytest.mark.parametrize("title", ["Harbor Supply invoice 7781", "Harbor Supply invoice, incl. renewable natural gas"])
@pytest.mark.parametrize("column", ["Line item", "Description", "Charge", "Meter"])
def test_each_line_keeps_its_own_fuel(tmp_path: Path, title: str, column: str) -> None:
    lines = [["Gas commodity", 1200, 900], ["Renewable natural gas", 300, 400]]
    assert _lines(tmp_path, title, [column, "Therms", "Amount"], lines) == [("natural_gas", 120), ("biogas", 30)]


def test_a_fuel_column_is_read_line_by_line(tmp_path: Path) -> None:
    lines = [["Natural gas", 1200], ["Renewable natural gas", 300], ["Natural gas", 100]]
    assert [f for f, _ in _lines(tmp_path, "Invoice", ["Fuel", "Therms"], lines)] == [
        "natural_gas", "biogas", "natural_gas"]


def test_a_renewable_gas_invoice_stays_renewable(tmp_path: Path) -> None:
    lines = [["Renewable natural gas", 300, 400]]
    assert _lines(tmp_path, "Renewable natural gas invoice", ["Line item", "Therms", "Amount"], lines) == [("biogas", 30)]
