"""Gaps left open by the reader fixes of 31 Dec (made-up data): remarks under a table, weights in common layouts,
plain invoice lines."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import mobile_combustion_extractor as mobile
from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService


def _read(tmp_path: Path, rows: list[list[Any]], module: Any = stationary) -> list[dict[str, Any]]:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "log.xlsx"
    book.save(path)
    reader = (module.MobileCombustionExtractor if module is mobile else module.StationaryCombustionExtractor)()
    targets = ExtractionTargetService().get_targets_for_canonical_type(module.CANONICAL_TYPE_ID)
    outcome = reader.extract(ParserService().parse_document(path, "D", "R"), targets, "EV")
    records: dict[int, dict[str, Any]] = {}
    for c in outcome.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c["normalized_value"]
    return list(records.values())


def _quantities(records: list[dict[str, Any]]) -> list[float]:
    return [r["activity_quantity"] for r in records if r.get("activity_quantity") is not None]


@pytest.mark.parametrize("module", [stationary, mobile])
@pytest.mark.parametrize("first", ["Date", "Vehicle"])
@pytest.mark.parametrize("remark", [["Note", "Gate code 1234"], ["Remarks:", "PO 4411 attached"],
                                    ["Account", "Number 88123"], ["Comments", "555 ext 2"]])
def test_a_remark_under_a_table_is_not_a_quantity(tmp_path: Path, module: Any, first: str, remark: list[str]) -> None:
    keys = ["2025-01-05", "2025-02-05"] if first == "Date" else ["TRK-1", "TRK-2"]
    rows = [[first, "Diesel gallons"], [keys[0], 100], [keys[1], 100]]
    for gap in ([], [[]]):
        assert _quantities(_read(tmp_path, rows + gap + [remark], module)) == [100, 100]


@pytest.mark.parametrize("figure", ["est 500", "approx. 500", "Actual 500", "500 delivered", "gal 500"])
def test_a_figure_with_its_usual_words_is_still_read(tmp_path: Path, figure: str) -> None:
    rows = [["Vehicle", "Diesel gallons"], ["TRK-1", 100], ["TRK-2", figure]]
    assert _quantities(_read(tmp_path, rows)) == [100, 500]


def test_a_number_inside_words_is_not_the_lines_figure(tmp_path: Path) -> None:
    rows = [["Date", "Diesel gallons"], ["2025-01-05", 100], ["2025-02-05", "see ticket 88"], ["2025-03-05", 100]]
    records = _read(tmp_path, rows)
    assert _quantities(records) == [100, 100] and len(records) == 3


def _units(records: list[dict[str, Any]]) -> list[str | None]:
    return [r.get("activity_unit") for r in records]


@pytest.mark.parametrize(("title", "unit"), [
    ("Coal deliveries (tons)", "short_ton"), ("Coal deliveries, weights in metric tons", "metric_ton"), ("Coal: tonnes", None),
])
def test_a_weight_column_takes_the_unit_the_title_states(tmp_path: Path, title: str, unit: str | None) -> None:
    rows = [[title], ["Date", "Weight"], ["2025-01-05", 12], ["2025-01-09", 13]]
    records = _read(tmp_path, rows)
    assert _quantities(records) == ([12, 13] if unit else [])  # a unit that is not stated plainly is not guessed
    if unit:
        assert _units(records) == [unit, unit]


def test_a_weight_column_with_no_unit_anywhere_stays_without_one(tmp_path: Path) -> None:
    records = _read(tmp_path, [["Coal deliveries"], ["Date", "Weight"], ["2025-01-05", 12], ["2025-01-09", 13]])
    assert _units(records) == [None]


@pytest.mark.parametrize("header", [["Date", "As received tons", "Dry tons"], ["Date", "Dry tons", "As received tons"]])
def test_the_as_received_weight_is_read_never_the_dry_one(tmp_path: Path, header: list[str]) -> None:
    at = header.index("As received tons")
    rows: list[list[Any]] = [["Coal lab"], header]
    for day, received, dry in (("2025-01-05", 12, 11), ("2025-01-09", 13, 12)):
        rows.append([day, received, dry] if at == 1 else [day, dry, received])
    assert _quantities(_read(tmp_path, rows)) == [12, 13]


def _bill(tmp_path: Path, lines: list[str]) -> list[dict[str, Any]]:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    for number, text in enumerate(["Harbor Supply Co", "Service period: 01/01/2025 - 01/31/2025", *lines]):
        page.insert_text((50, 50 + 16 * number), text, fontsize=9)
    path = tmp_path / "bill.pdf"
    document.save(path)
    targets = ExtractionTargetService().get_targets_for_canonical_type(stationary.CANONICAL_TYPE_ID)
    outcome = stationary.StationaryCombustionExtractor().extract(
        ParserService().parse_document(path, "D", "R"), targets, "EV")
    records: dict[int, dict[str, Any]] = {}
    for c in outcome.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c["normalized_value"]
    return list(records.values())


@pytest.mark.parametrize(("lines", "quantities"), [
    (["Natural gas 1,200 therms $900"], [120]),
    (["Natural gas 1,200 therms $900.00", "Delivery charge $50.00", "Total $950.00"], [120]),
    (["Propane 250 gallons @ $2.10 $525.00"], [250]),
    (["Coal delivered 24.6 tonnes"], [24.6]),
    (["Coal deliveries", "Truck 101 12.5 tons", "Truck 102 14.0 tons", "Total for January 26.5 tons"], [12.5, 14]),
    (["Coal deliveries", "Truck 101 12.5 tons", "Truck 102 14.0 tons"], [12.5, 14]),
    # anything that leaves it unclear stays empty
    (["Coal deliveries", "Truck 101 12.5 tons", "Truck 102 14.0 tons", "Total for January 40 tons"], []),
    (["Natural gas 1,200 therms $900", "Natural gas 1,200 therms $80"], []),
    (["Natural gas 1,200 therms $900", "Contract minimum 5,000 therms"], []),
    (["Natural gas budget 1,200 therms $900"], []),
    (["Natural gas 1,200 therms"], []),
])
def test_plain_lines_of_a_bill_or_a_delivery_list(tmp_path: Path, lines: list[str], quantities: list[float]) -> None:
    assert _quantities(_bill(tmp_path, lines)) == quantities
