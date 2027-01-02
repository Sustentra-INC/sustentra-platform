"""PRO-146: a vehicle log with a "Diesel gallons" table and a "Gasoline gallons" table under it was read for the first
table only and looked complete. With a table that was not read, what was read is kept and each quantity is
flagged for a person."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.services import mobile_combustion_extractor as mobile
from backend.app.services import stationary_combustion_extractor as stationary
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService

DIESEL = [["Vehicle", "Diesel gallons"], ["TRK-1", 10], ["TRK-2", 20]]
GASOLINE = [["Vehicle", "Gasoline gallons"], ["CAR-1", 30], ["CAR-2", 40]]


def _read(tmp_path: Path, rows: list[list[Any]], module: Any = mobile) -> Any:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "log.xlsx"
    book.save(path)
    reader = (module.MobileCombustionExtractor if module is mobile else module.StationaryCombustionExtractor)()
    targets = ExtractionTargetService().get_targets_for_canonical_type(module.CANONICAL_TYPE_ID)
    return reader.extract(ParserService().parse_document(path, "D", "R"), targets, "EV")


def _gallons(outcome: Any) -> list[float]:
    return [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"]


def _is_held(outcome: Any) -> None:
    quantities = [c for c in outcome.candidates if c["field_name"] == "activity_quantity"]
    assert outcome.halt_reason is None and quantities and all(c["normalized_value"] is not None for c in quantities)
    assert all("period_rows_not_read" in c["validation_flags"] for c in quantities)
    assert any("period rows were not read as records" in note for note in outcome.notes)


@pytest.mark.parametrize("rows", [
    DIESEL + GASOLINE,
    DIESEL + [[]] + GASOLINE,
    DIESEL + [["Total", 30]] + [[]] + GASOLINE,
    [["Diesel fuel"]] + DIESEL + [[]] + [["Company cars"]] + GASOLINE,
    [["Diesel fuel"], ["Vehicle", "Gallons"], ["TRK-1", 10], [], ["Gasoline"], ["Unit", "Gallons"], ["CAR-1", 30]],
])
def test_an_unread_table_of_another_fuel_holds_what_was_read(tmp_path: Path, rows: list[list[Any]]) -> None:
    _is_held(_read(tmp_path, rows))


def test_a_second_table_of_the_documents_own_fuel_does_not_hold_it(tmp_path: Path) -> None:
    """The read lines name no fuel of their own; the file's is diesel, and so is the second table's."""

    outcome = _read(tmp_path, [["Diesel fuel"], ["Vehicle", "Gallons"], ["TRK-1", 10], [], ["Tank", "Diesel gallons"],
                               ["T-1", 30]])
    assert outcome.halt_reason is None and _gallons(outcome) == [10]


def test_two_boiler_tables_are_held_the_same_way(tmp_path: Path) -> None:
    outcome = _read(tmp_path, [["Boiler fuel log"], ["Boiler", "Diesel gallons"], ["B-1", 10], ["B-2", 20], [],
                               ["Boiler", "Propane gallons"], ["B-3", 30]], stationary)
    _is_held(outcome)


@pytest.mark.parametrize("below", [
    [],
    [[], ["Vehicle", "Gasoline gallons"]],  # a heading with nothing under it
    [[], ["Vehicle", "Gasoline gallons"], ["CAR-1", None], ["Total", 0]],  # no figure to lose
    [[], ["Note", "Gasoline card was cancelled"]],
])
def test_one_table_is_read_as_before(tmp_path: Path, below: list[list[Any]]) -> None:
    outcome = _read(tmp_path, DIESEL + below)
    assert outcome.halt_reason is None
    assert _gallons(outcome) == [10, 20]


LOG = [["Date", "Diesel gallons"], ["2025-01-05", 100], ["2025-02-05", 100], []]


@pytest.mark.parametrize("module", [mobile, stationary])
def test_a_second_table_of_the_same_fuel_that_adds_up_to_more_holds_what_was_read(tmp_path: Path, module: Any) -> None:
    outcome = _read(tmp_path, LOG + [["Unit", "Diesel gallons"], ["Boiler 2", 300], ["Gen 1", 50]], module)
    _is_held(outcome)


@pytest.mark.parametrize("second", [
    [["Unit", "Diesel gallons"], ["Boiler 2", 150], ["Gen 1", 50]],  # a summary of the read lines
    [["Unit", "Diesel gallons"], ["Boiler 2", 150], ["Gen 1", 50], ["Total", 200]],
    [["Budget"], ["Unit", "Diesel gallons"], ["Boiler 2", 300], ["Gen 1", 50]],
    [["Tank", "Diesel gallons in stock"], ["T1", 300], ["T2", 50]],
])
def test_a_second_table_that_is_no_further_use_is_left_alone(tmp_path: Path, second: list[list[Any]]) -> None:
    outcome = _read(tmp_path, LOG + second, stationary)
    assert outcome.halt_reason is None and _gallons(outcome) == [100, 100]


def test_a_heating_oil_table_under_a_diesel_one_is_said(tmp_path: Path) -> None:
    outcome = _read(tmp_path, [["Diesel fuel"], ["Vehicle", "Gallons"], ["TRK-1", 100], ["TRK-2", 100], [],
                               ["Heating oil"], ["Unit", "Gallons"], ["B-1", 40]])
    _is_held(outcome)
