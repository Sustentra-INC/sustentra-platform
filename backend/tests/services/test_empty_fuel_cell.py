"""A table line whose fuel cell is empty has no fuel: another line's fuel is never used for it. It takes one only
where the document itself says it for that line. All documents here are invented."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

HEADER = ["Date", "Vehicle", "Fuel", "Gallons"]
MIXED = [["2025-01-09", "VAN-1", "Gasoline", 11], ["2025-02-09", "TRK-2", "", 22], ["2025-03-09", "TRK-3", "Diesel", 12]]


def _records(folder: Path, rows: list[list[Any]], fmt: str = "csv",
             kind: str = "CT-S1-MOBFUEL") -> list[dict[str, dict]]:
    path = folder / f"log.{fmt}"
    if fmt == "csv":
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows(rows)
    else:
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
    parsed = ParserService().parse_document(path, document_id="DOC-1", processing_run_id="RUN-1")
    reader = MobileCombustionExtractor() if kind == "CT-S1-MOBFUEL" else StationaryCombustionExtractor()
    outcome = reader.extract(parsed, ExtractionTargetService().get_targets_for_canonical_type(kind), "EV-1")
    records: dict[str, dict[str, dict]] = {}
    for candidate in outcome.candidates:
        key = str(candidate["source_reference"].get("record_key"))
        records.setdefault(key, {})[candidate["field_name"]] = candidate
    return list(records.values())


def _values(records: list[dict[str, dict]], field: str = "fuel_type") -> list[Any]:
    return [r[field]["normalized_value"] for r in records]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_empty_cell_takes_no_other_lines_fuel(tmp_path: Path, fmt: str) -> None:
    records = _records(tmp_path, [HEADER, *MIXED], fmt)
    assert _values(records) == ["gasoline", None, "diesel"]
    assert records[1]["fuel_type"]["raw_value"] is None
    assert _values(records, "activity_quantity") == [11, 22, 12]
    assert _values(records, "vehicle_or_equipment_id") == ["VAN-1", "TRK-2", "TRK-3"]


def test_a_line_that_names_a_fuel_nothing_knows_is_not_a_log_of_one_fuel(tmp_path: Path) -> None:
    rows = [HEADER, MIXED[0], MIXED[1], ["2025-03-09", "TRK-3", "Hydrogen", 12]]
    assert _values(_records(tmp_path, rows)) == ["gasoline", None, None]


@pytest.mark.parametrize("caption", ["Fuel: Diesel", "Diesel purchases 2025"])
def test_one_fuel_the_document_states_for_all_lines_is_kept(tmp_path: Path, caption: str) -> None:
    rows = [[caption], HEADER, ["2025-01-09", "VAN-1", "", 11], ["2025-02-09", "TRK-2", "", 22]]
    assert _values(_records(tmp_path, rows)) == ["diesel", "diesel"]


def test_a_quantity_column_that_names_the_fuel_speaks_for_its_lines(tmp_path: Path) -> None:
    rows = [["Date", "Vehicle", "Fuel", "Diesel Gallons"], ["2025-01-09", "VAN-1", "", 11],
            ["2025-02-09", "TRK-2", "", 22]]
    assert _values(_records(tmp_path, rows)) == ["diesel", "diesel"]


@pytest.mark.parametrize("caption", ["Diesel and gasoline purchases 2025", "Diesel purchases 2025"])
def test_a_title_that_the_lines_do_not_bear_out_fills_nothing(tmp_path: Path, caption: str) -> None:
    assert _values(_records(tmp_path, [[caption], HEADER, *MIXED]))[1] is None


def test_a_fuel_column_left_empty_on_every_line_takes_the_one_fuel_of_the_title(tmp_path: Path) -> None:
    rows = [["Diesel log"], ["Month", "Fuel", "Gallons"], ["January 2025", "", 11], ["February 2025", "", 22]]
    assert _values(_records(tmp_path, rows, kind="CT-S1-FUELQTY")) == ["diesel", "diesel"]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_a_stationary_log_by_month(tmp_path: Path, fmt: str) -> None:
    rows = [["Month", "Fuel", "Gallons"], ["January 2025", "Diesel", 11], ["February 2025", "", 22],
            ["March 2025", "Propane", 23]]
    records = _records(tmp_path, rows, fmt, "CT-S1-FUELQTY")
    assert _values(records) == ["diesel", None, "propane"]
    assert _values(records, "activity_quantity") == [11, 22, 23]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_a_second_table_whose_quantity_header_names_the_fuel_keeps_the_whole_log(tmp_path: Path, fmt: str) -> None:
    """The header states the empty cells' fuel, so the log's two fuels contradict nothing: every line is read."""

    rows = [["Fleet log 2025"], HEADER, ["2025-01-05", "V00", "Diesel", 11], ["2025-02-05", "V01", "Diesel", 12],
            ["2025-03-05", "V02", "Diesel", 13], ["2025-04-05", "V03", "Gasoline", 14], [],
            ["Date", "Vehicle", "Gasoline gallons", "Fuel"], ["2025-05-05", "V10", 15, ""],
            ["2025-06-05", "V11", 16, "Gasoline"], ["2025-07-05", "V12", 17, ""]]
    records = _records(tmp_path, rows, fmt)
    assert _values(records) == ["diesel"] * 3 + ["gasoline"] * 4
    assert _values(records, "activity_quantity") == [11, 12, 13, 14, 15, 16, 17]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_two_tables_of_different_fuels_are_held_not_read_halfway(tmp_path: Path, fmt: str) -> None:
    rows = [["Date", "Vehicle", "Diesel gallons", "Fuel"], ["2025-01-05", "V00", 11, ""],
            ["2025-02-05", "V01", 12, "Diesel"], [], ["Date", "Vehicle", "Gasoline gallons", "Fuel"],
            ["2025-05-05", "V10", 13, "Gasoline"], ["2025-06-05", "V11", 14, "Gasoline"]]
    assert _records(tmp_path, rows, fmt) == []
