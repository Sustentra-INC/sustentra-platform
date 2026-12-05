"""Real .xlsx files (built here with openpyxl, all data invented and hand-worked): a two-column usage table, a unit
stated elsewhere on the sheet, and one site per sheet with a Summary sheet that repeats the sites."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _read(tmp_path: Path, targets: list[dict], sheets: dict[str, list[list[Any]]], hidden: tuple[str, ...] = ()):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
        if name in hidden:
            sheet.sheet_state = "hidden"
    path = tmp_path / "log.xlsx"
    book.save(path)
    outcome = StationaryCombustionExtractor().extract(ExcelParser().parse(path, "DOC-1", "RUN-1"), targets, "EV-1")
    return [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


def _units(q: list[dict]) -> list[Any]:
    return [c.get("raw_unit") or c.get("unit") for c in q]


def test_two_columns_with_the_unit_in_the_header(tmp_path: Path, targets: list[dict]) -> None:
    q = _read(tmp_path, targets, {"Fuel": [["Fuel", "Quantity (gal)"], ["Diesel", 100], ["Propane", 40]]})
    assert [float(c["normalized_value"]) for c in q] == [100, 40]  # 140 gal
    assert _units(q) == ["gal", "gal"]


def test_two_columns_with_the_unit_stated_above(tmp_path: Path, targets: list[dict]) -> None:
    rows = [["Fuel use log"], ["All quantities in gallons"], ["Fuel", "Quantity"], ["Diesel", 100], ["Propane", 40]]
    q = _read(tmp_path, targets, {"Fuel": rows})
    assert [float(c["normalized_value"]) for c in q] == [100, 40]
    assert all(c["validation_flags"] == ["unit_from_sheet_note"] for c in q)  # found, and a person confirms it
    assert _units(q) == ["gal", "gal"]


def test_two_columns_with_a_unit_row(tmp_path: Path, targets: list[dict]) -> None:
    rows = [["Unit", "gal"], [], ["Fuel", "Quantity"], ["Diesel", 100]]
    q = _read(tmp_path, targets, {"Fuel": rows})
    assert [float(c["normalized_value"]) for c in q] == [100]
    assert q[0]["validation_flags"] == ["unit_from_document_line"]  # read by the document-unit path, flagged for a person


def test_no_unit_anywhere_is_read_without_one(tmp_path: Path, targets: list[dict]) -> None:
    q = _read(tmp_path, targets, {"Fuel": [["Fuel", "Quantity"], ["Diesel", 100], ["Propane", 40]]})
    assert [float(c["normalized_value"]) for c in q] == [100, 40]  # as written: no unit is assumed
    assert _units(q) == [None, None]
    assert all("unit_missing" in c["validation_flags"] for c in q)


def test_two_different_stated_units_give_no_unit(tmp_path: Path, targets: list[dict]) -> None:
    rows = [["All quantities in gallons"], ["Quantities in litres"], ["Fuel", "Quantity"], ["Diesel", 100]]
    q = _read(tmp_path, targets, {"Fuel": rows})
    assert _units(q) == [None] and "unit_missing" in q[0]["validation_flags"]


@pytest.mark.parametrize("rows", [
    [["Fuel", "kg CO2/gal"], ["Diesel", 10.21], ["Propane", 5.72]],  # a factor table
    [["Fuel", "kg CO2 per gallon"], ["Diesel", 10.21]],
    [["Account", "Amount ($)"], ["Fuel", 1200], ["Repairs", 300]],  # a GL / cost table
    [["Account", "Amount ($)"], ["Diesel fuel", 1200], ["Propane fuel", 300]],  # a GL line that names a fuel
    [["Item", "Quantity"], ["Total", 140]],  # a totals block
    [["Totals"], ["Fuel", "Quantity (gal)"], ["Total", 140]],
])
def test_two_column_tables_that_are_not_usage_are_not_read(tmp_path: Path, targets: list[dict],
                                                           rows: list[list[Any]]) -> None:
    assert _read(tmp_path, targets, {"Sheet1": rows}) == []


def test_a_total_row_is_not_counted(tmp_path: Path, targets: list[dict]) -> None:
    q = _read(tmp_path, targets, {"Fuel": [["Product", "Gallons"], ["Diesel", 100], ["Propane", 40], ["Total", 140]]})
    assert sum(float(c["normalized_value"]) for c in q) == 140  # not 280


def _site(name: str, product: str, gallons: int) -> list[list[Any]]:
    return [["Facility", f"{name} Plant"], [], ["Product", "Gallons"], [product, gallons]]


def _facilities(q: list[dict]) -> list[Any]:
    return [c.get("facility") for c in q]


def test_each_sheet_is_its_own_site(tmp_path: Path, targets: list[dict]) -> None:
    q = _read(tmp_path, targets, {"North": _site("North", "Diesel", 100), "South": _site("South", "Propane", 70)})
    assert sorted(float(c["normalized_value"]) for c in q) == [70, 100]  # 170 gal: the second site is not lost
    assert all(c["validation_flags"] == [] for c in q)


def test_a_summary_sheet_repeating_the_sites_is_not_counted_again(tmp_path: Path, targets: list[dict]) -> None:
    summary = [["Site", "Fuel", "Gallons"], ["North Plant", "Diesel", 100], ["South Plant", "Propane", 70]]
    q = _read(tmp_path, targets, {"North": _site("North", "Diesel", 100), "South": _site("South", "Propane", 70),
                                  "Summary": summary})
    counted = [c for c in q if "possible_double_count" not in c["validation_flags"]]
    assert sum(float(c["normalized_value"]) for c in counted) == 170  # not 340
    assert len(q) - len(counted) == 2  # the two repeated lines are flagged for a person, not dropped


def test_a_hidden_sheet_is_skipped(tmp_path: Path, targets: list[dict]) -> None:
    q = _read(tmp_path, targets, {"North": _site("North", "Diesel", 100), "South": _site("South", "Propane", 70)},
              hidden=("South",))
    assert [float(c["normalized_value"]) for c in q] == [100]


# --- a unit stated by a note is taken only when the note is plain, next to the table, on the table's sheet ---

_TABLE = [["Fuel", "Quantity"], ["Diesel", 100]]


def _no_unit(q: list[dict]) -> None:
    assert [float(c["normalized_value"]) for c in q] == [100]
    assert _units(q) == [None] and "unit_missing" in q[0]["validation_flags"]


def test_a_note_on_another_sheet_does_not_apply(tmp_path: Path, targets: list[dict]) -> None:  # F1
    _no_unit(_read(tmp_path, targets, {"A": [["All quantities in gallons"]], "B": _TABLE}))


def test_a_note_over_another_section_does_not_apply(tmp_path: Path, targets: list[dict]) -> None:  # F2
    gas = [["Quantities in therms"], ["Natural gas to the boiler house"], [], ["Diesel"]]
    _no_unit(_read(tmp_path, targets, {"S": gas + _TABLE}))
    far = [["Quantities in gallons"], [], *_TABLE]  # a blank row between the note and the header
    _no_unit(_read(tmp_path, targets, {"S": far}))
    three = [["Quantities in gallons"], ["Prepared by Ada"], ["Plant 1"], *_TABLE]  # three rows up
    _no_unit(_read(tmp_path, targets, {"S": three}))


@pytest.mark.parametrize("note", [
    "Quantities in gallons except propane in lbs",
    "Quantities in gallons, natural gas in therms",
    "Quantities in gallons (propane in lbs)",
    "Quantities in US gallons unless noted",
    "Quantities in gallons but gas in therms",
])
def test_a_note_with_a_qualifier_is_not_taken(tmp_path: Path, targets: list[dict], note: str) -> None:  # F3
    _no_unit(_read(tmp_path, targets, {"S": [[note], *_TABLE]}))


@pytest.mark.parametrize("note", ["Usage factors in mmbtu", "Values in MMBtu per gallon", "Quantities in gallons per hour"])
def test_a_factor_or_rate_note_is_not_a_quantity_unit(tmp_path: Path, targets: list[dict], note: str) -> None:  # F4
    _no_unit(_read(tmp_path, targets, {"S": [[note], *_TABLE]}))


def test_a_unit_from_a_note_is_flagged_for_review(tmp_path: Path, targets: list[dict]) -> None:  # F5
    q = _read(tmp_path, targets, {"S": [["All quantities in gallons"], *_TABLE]})
    assert _units(q) == ["gal"] and q[0]["validation_flags"] == ["unit_from_sheet_note"]


@pytest.mark.parametrize("note, row", [
    ("Quantities in gallons", ["Natural gas", 100]),  # gas is not read in gallons
    ("Quantities in therms", ["Diesel", 100]),  # a liquid is not read in therms
    ("Quantities in MMBtu", ["Propane", 100]),
])
def test_a_note_unit_that_cannot_fit_the_fuel_is_not_taken(tmp_path: Path, targets: list[dict], note: str,
                                                            row: list[Any]) -> None:  # F5
    q = _read(tmp_path, targets, {"S": [[note], ["Fuel", "Quantity"], row]})
    assert _units(q) == [None]
    assert {"unit_missing", "sheet_note_unit_not_fit"} <= set(q[0]["validation_flags"])
