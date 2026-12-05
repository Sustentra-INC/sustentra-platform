"""A two-column usage table in a CSV file is read exactly like the same table in an .xlsx workbook: the unit from the
header, the sheet note with its review flags, and the same refusals for factor tables, ledger amounts and totals
blocks. Every case builds one table twice, as a real .xlsx and a real .csv, and compares what the extractor makes of
each. All data is invented and hand-worked."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.adapters.parsers.csv_parser import CsvParser
from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _outcome(parser_output: dict, targets: list[dict]) -> list[tuple[Any, ...]]:
    """Every candidate as (field, record index, value, raw, flags), without where it was found."""

    candidates = StationaryCombustionExtractor().extract(parser_output, targets, "EV-1").candidates
    return sorted((c["field_name"], c.get("record_index"), str(c.get("normalized_value")), str(c.get("raw_value")),
                   tuple(sorted(c.get("validation_flags") or []))) for c in candidates)


def _both(rows: list[list[Any]], targets: list[dict], tmp_path: Path) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    book = openpyxl.Workbook()
    book.active.title = "S"
    for row in rows:
        book.active.append(row)
    book.save(tmp_path / "t.xlsx")
    with (tmp_path / "t.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    xlsx = _outcome(ExcelParser().parse(tmp_path / "t.xlsx", "DOC-1", "R"), targets)
    csv_ = _outcome(CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R"), targets)
    return xlsx, csv_


def _usage(found: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """(value, unit, quantity flags) of each usage line."""

    quantities = [c for c in found if c[0] == "activity_quantity" and c[2] != "None"]
    units = [c for c in found if c[0] == "activity_unit"] if quantities else []  # nothing read: one empty pair
    assert len(quantities) == len(units)
    return [(float(q[2]), u[2] if u[2] != "None" else None, q[4]) for q, u in zip(quantities, units)]


def _same(rows: list[list[Any]], targets: list[dict], tmp_path: Path) -> list[tuple[Any, ...]]:
    xlsx, csv_ = _both(rows, targets, tmp_path)
    assert csv_ == xlsx  # identical candidates: values, units, record indexes, flags
    return _usage(csv_)


def test_fuel_and_quantity_with_the_unit_in_the_header(targets: list[dict], tmp_path: Path) -> None:
    # 100 gal and 50 gal as printed (a gallon is the base unit: nothing is converted), no review flag
    assert _same([["Fuel", "Quantity (gal)"], ["Diesel", 100], ["Propane", 50]], targets, tmp_path) == [
        (100.0, "gal", ()), (50.0, "gal", ())]


def test_product_and_gallons(targets: list[dict], tmp_path: Path) -> None:
    assert _same([["Product", "Gallons"], ["Diesel", 100], ["Propane", 50]], targets, tmp_path) == [
        (100.0, "gal", ()), (50.0, "gal", ())]


def test_a_csv_of_months_keeps_its_period_row_read(targets: list[dict], tmp_path: Path) -> None:
    # Months and quarters, one per row, are the period-row read's (with its rule that a usage history is not the
    # bill's usage); the two-column table read does not take them over for a CSV file.
    rows = [["Fuel Type", "Natural Gas"], ["Usage History", ""], ["Month", "Therms"], ["January", 90], ["February", 91]]
    with (tmp_path / "h.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    found = _outcome(CsvParser().parse(tmp_path / "h.csv", "DOC-1", "R"), targets)
    assert [c for c in found if c[0] == "activity_quantity" and c[2] != "None"] == []


@pytest.mark.parametrize("note", [["All quantities in gallons"], ["Units: gal"], ["Unit", "gal"]])
def test_a_sheet_note_gives_the_unit_and_is_flagged(targets: list[dict], tmp_path: Path, note: list[str]) -> None:
    [(value, unit, flags)] = _same([note, ["Fuel", "Quantity"], ["Diesel", 100]], targets, tmp_path)
    assert (value, unit) == (100.0, "gal") and "unit_from_sheet_note" in flags


def test_a_note_that_cannot_be_the_fuels_unit_is_not_taken(targets: list[dict], tmp_path: Path) -> None:
    [(value, unit, flags)] = _same([["Units: therms"], ["Fuel", "Quantity"], ["Diesel", 100]], targets, tmp_path)
    assert (value, unit) == (100.0, None) and "unit_missing" in flags and "sheet_note_unit_not_fit" in flags


@pytest.mark.parametrize("rows", [
    [["Fuel", "Quantity"], ["Diesel", 100]],  # no unit anywhere
    [["All quantities in gallons except propane"], ["Fuel", "Quantity"], ["Diesel", 100]],  # a qualified note
    [["All quantities in gallons"], [], ["Fuel", "Quantity"], ["Diesel", 100]],  # a blank row between
    [["All quantities in gallons"], ["Prepared by", "Facilities"], ["Fuel", "Quantity"], ["Diesel", 100]],  # a table row between
])
def test_no_note_no_unit(targets: list[dict], tmp_path: Path, rows: list[list[Any]]) -> None:
    [(value, unit, flags)] = _same(rows, targets, tmp_path)
    assert (value, unit) == (100.0, None) and "unit_missing" in flags and "unit_from_sheet_note" not in flags


def test_a_note_above_a_second_table_reads_the_same_in_both(targets: list[dict], tmp_path: Path) -> None:
    rows = [["Fuel", "Quantity (gal)"], ["Diesel", 100], [], ["Units: L"], ["Fuel", "Quantity"], ["Propane", 500]]
    xlsx, csv_ = _both(rows, targets, tmp_path)
    assert csv_ == xlsx


@pytest.mark.parametrize("rows", [
    [["Fuel", "kg CO2/gal"], ["Diesel", 10.21]],  # an emission factor table
    [["Fuel", "Heat content (MMBtu/gal)"], ["Diesel", 0.138]],  # a heat content table
    [["Account", "Amount ($)"], ["Fuel", 1200], ["Electricity", 800]],  # a ledger
])
def test_factor_and_ledger_tables_are_not_usage(targets: list[dict], tmp_path: Path, rows: list[list[Any]]) -> None:
    assert _same(rows, targets, tmp_path) == []


def test_a_totals_block_is_not_read_as_usage(targets: list[dict], tmp_path: Path) -> None:
    found = _same([["Fuel", "Quantity (gal)"], ["Diesel", 100], ["Total", 100], ["Grand total", 100]], targets, tmp_path)
    assert found == [(100.0, "gal", ())]  # the Total row is never a second record


def test_two_records_in_order_read_the_same_in_both(targets: list[dict], tmp_path: Path) -> None:
    found = _same([["Fuel", "Quantity (gal)"], ["Diesel", 100], ["Propane", 50]], targets, tmp_path)
    assert [v for v, _, _ in found] == [100.0, 50.0]


def test_a_three_column_csv_is_read_as_before(targets: list[dict], tmp_path: Path) -> None:
    rows = [["Meter", "Fuel", "Quantity (gal)"], ["M-1", "Diesel", 100], ["M-2", "Propane", 50]]
    assert _same(rows, targets, tmp_path) == [(100.0, "gal", ()), (50.0, "gal", ())]
    # a blank middle cell: the quantity is still the third column, and nothing is guessed for the blank
    rows = [["Meter", "Fuel", "Quantity (gal)"], ["M-1", "", 100]]
    xlsx, csv_ = _both(rows, targets, tmp_path)
    assert csv_ == xlsx


def test_a_two_column_text_line_in_a_pdf_or_text_source_is_still_not_read(targets: list[dict]) -> None:
    # the column positions are a CSV's own: a text line "Fuel   Quantity" has none and is not a table
    from backend.app.adapters.parsers.text_parser import TextParser  # noqa: PLC0415

    import tempfile  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "t.txt"
        path.write_text("Fuel   Quantity (gal)\nDiesel   100\nPropane   50\n")
        found = _usage(_outcome(TextParser().parse(path, "DOC-1", "R"), targets))
    assert found == []
