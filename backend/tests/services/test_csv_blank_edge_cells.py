"""A CSV row whose last (or first) cell is empty keeps its column count: the empty cell is an empty cell, never a
shorter row. Every case builds one table as a real .xlsx and a real .csv and expects the readers to make the same
candidates from each. All data is invented."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.adapters.parsers.csv_parser import CsvParser
from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.electricity_extractor import ElectricityExtractor
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.refrigerant_extractor import RefrigerantServiceExtractor
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.app.services.thermal_extractor import ThermalExtractor

READERS: dict[str, Any] = {
    "CT-S1-REFRSVC": RefrigerantServiceExtractor,
    "CT-S1-MOBFUEL": MobileCombustionExtractor,
    "CT-S1-FUELQTY": StationaryCombustionExtractor,
    "CT-S2-ELEC": ElectricityExtractor,
    "CT-S2-THERMAL": ThermalExtractor,
}


def _read(parser_output: dict, canonical: str) -> list[tuple[Any, ...]]:
    targets = ExtractionTargetService().get_targets_for_canonical_type(canonical)
    candidates = READERS[canonical]().extract(parser_output, targets, "EV-1").candidates
    return sorted((c["field_name"], c.get("record_index"), str(c.get("normalized_value")))
                  for c in candidates)


def _both(rows: list[list[Any]], canonical: str, tmp_path: Path) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    book = openpyxl.Workbook()
    book.active.title = "Log"
    for row in rows:
        book.active.append([None if v == "" else v for v in row])
    book.save(tmp_path / "t.xlsx")
    with (tmp_path / "t.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return (_read(ExcelParser().parse(tmp_path / "t.xlsx", "DOC-1", "R"), canonical),
            _read(CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R"), canonical))


def _count(found: list[tuple[Any, ...]], field: str) -> int:
    return sum(1 for c in found if c[0] == field)


LEAK_LOG = [
    ["Date", "Equipment", "Gas", "Added", "Recovered"],
    ["2025-01-10", "RTU-1", "R-410A", 4.2, ""],
    ["2025-02-11", "RTU-2", "R-410A", 3.1, ""],
    ["2025-03-12", "Chiller-1", "R-134a", 5.0, ""],
    ["2025-04-13", "RTU-3", "R-410A", 6.0, 2.5],
]


def test_leak_log_with_blank_recovered_cells_reads_all_four_rows(tmp_path: Path) -> None:
    xlsx, csv_ = _both(LEAK_LOG, "CT-S1-REFRSVC", tmp_path)
    assert _count(csv_, "refrigerant_type") == 4
    assert csv_ == xlsx


def test_csv_parser_keeps_the_empty_last_cell_in_the_table_rows(tmp_path: Path) -> None:
    (tmp_path / "t.csv").write_text("A,B,C\n1,2,\n,2,3\n", encoding="utf-8")
    output = CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R")
    assert output["tables"][0]["rows"] == [["A", "B", "C"], ["1", "2", ""], ["", "2", "3"]]


def test_leak_log_with_a_blank_first_cell_keeps_every_column_in_place(tmp_path: Path) -> None:
    rows = [row[:] for row in LEAK_LOG]
    rows[1][0] = ""  # no date on the first row: the gas and the amount must not slide one column left
    xlsx, csv_ = _both(rows, "CT-S1-REFRSVC", tmp_path)
    assert _count(csv_, "refrigerant_type") == 4
    assert csv_ == xlsx


FLEET_LOG = [
    ["Date", "Vehicle", "Fuel Type", "Gallons", "Odometer"],
    ["2025-01-05", "Truck-12", "Diesel", 31.5, ""],
    ["2025-01-19", "Truck-12", "Diesel", 28.0, ""],
    ["2025-02-02", "Van-3", "Gasoline", 14.2, 48210],
]


def test_fleet_log_with_a_blank_last_column_reads_every_row(tmp_path: Path) -> None:
    xlsx, csv_ = _both(FLEET_LOG, "CT-S1-MOBFUEL", tmp_path)
    assert _count(csv_, "activity_quantity") == 3
    assert csv_ == xlsx


FUEL_TABLE = [
    ["Fuel", "Quantity (gal)", "Notes"],
    ["Diesel", 100, ""],
    ["Propane", 50, ""],
    ["Fuel Oil", 75, "estimated"],
]


def test_fuel_table_with_a_blank_last_column_reads_every_row(tmp_path: Path) -> None:
    xlsx, csv_ = _both(FUEL_TABLE, "CT-S1-FUELQTY", tmp_path)
    assert _count(csv_, "activity_quantity") == 3
    assert csv_ == xlsx


def test_fuel_table_with_a_blank_first_column_keeps_each_quantity_with_its_fuel(tmp_path: Path) -> None:
    rows = [["Site", "Fuel", "Quantity (gal)"], ["", "Diesel", 100], ["", "Propane", 50], ["Depot", "Fuel Oil", 75]]
    xlsx, csv_ = _both(rows, "CT-S1-FUELQTY", tmp_path)
    assert _count(csv_, "activity_quantity") == 3
    assert csv_ == xlsx


ELECTRICITY = [
    ["Meter", "Period", "Usage (kWh)", "Comment"],
    ["M-1", "2025-01", 1200, ""],
    ["M-1", "2025-02", 1100, ""],
    ["M-1", "2025-03", 1300, "read late"],
]


@pytest.mark.parametrize("canonical", ["CT-S2-ELEC", "CT-S2-THERMAL"])
def test_utility_tables_with_a_blank_last_column_match_the_workbook(canonical: str, tmp_path: Path) -> None:
    xlsx, csv_ = _both(ELECTRICITY, canonical, tmp_path)
    assert csv_ == xlsx


# --- a value that holds the parser's own separator or a line break, or whose edge looks like one --------------------
PIPE_VALUES = [
    ["Account", "Fuel", "Quantity (gal)", "Notes"],
    ["Acct | 123", "Diesel", 100, ""],
    ["Acct | 456", "Propane", 50, "a | b"],
    ["|", "Fuel Oil", 75, "ends |"],
    ["| lead", "Diesel", 20, "x"],
]


@pytest.mark.parametrize("canonical", ["CT-S1-FUELQTY", "CT-S2-ELEC", "CT-S2-THERMAL", "CT-S1-MOBFUEL", "CT-S1-REFRSVC"])
def test_every_reader_matches_the_workbook_for_pipe_values(canonical: str, tmp_path: Path) -> None:
    xlsx, csv_ = _both(PIPE_VALUES, canonical, tmp_path)
    assert csv_ == xlsx


def test_pipe_values_do_not_add_columns_for_the_fuel_reader(tmp_path: Path) -> None:
    xlsx, csv_ = _both(PIPE_VALUES, "CT-S1-FUELQTY", tmp_path)
    assert _count(csv_, "activity_quantity") == 4
    assert csv_ == xlsx


def test_quoted_multiline_value_stays_one_row_with_its_columns(tmp_path: Path) -> None:
    rows = [["Fuel", "Quantity (gal)", "Notes"], ["Diesel", 100, "line one\nline two"],
            ["Propane", 50, "ok"], ["Fuel Oil", 75, "a\n\nb\nc"]]
    xlsx, csv_ = _both(rows, "CT-S1-FUELQTY", tmp_path)
    assert _count(csv_, "activity_quantity") == 3
    assert csv_ == xlsx


def test_multiline_value_in_the_first_column_does_not_shift_the_quantity(tmp_path: Path) -> None:
    rows = [["Fuel", "Quantity (gal)"], ["Diesel\n(on site)", 100], ["Propane", 50]]
    xlsx, csv_ = _both(rows, "CT-S1-FUELQTY", tmp_path)
    assert _count(csv_, "activity_quantity") == 2
    assert csv_ == xlsx


def test_source_reference_names_the_real_column_after_a_pipe_value(tmp_path: Path) -> None:
    book = [["Account", "Fuel", "Quantity (gal)"], ["Acct | 1", "Diesel", 100], ["Acct | 2", "Propane", 50]]
    (tmp_path / "t.csv").write_text("\n".join(",".join(f'"{v}"' for v in r) for r in book), encoding="utf-8")
    output = CsvParser().parse(tmp_path / "t.csv", "DOC-1", "R")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")
    found = StationaryCombustionExtractor().extract(output, targets, "EV-1").candidates
    qty = [c for c in found if c["field_name"] == "activity_quantity"]
    assert len(qty) == 2
    assert {c["source_reference"].get("cell_or_range") for c in qty} == {"C2", "C3"}
