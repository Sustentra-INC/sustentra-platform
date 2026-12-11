"""Finish of the stationary reader (MVP-442): six gaps left after the PR 602 review. All data is invented.

A1 a sheet title and a column that name different fuels are held; A2 a title or first header line that says forklift is
never stationary; A3 a steam-named supplier on a therms-only bill is not natural gas; A4 a Word table row that names a forklift
or fleet fuel is a line of the table, not its header; A5 a forklift count column beside a boiler column reads the boiler;
A6 a month label still dates its row when the table has a Days column.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.adapters.parsers.docx_parser import DocxParser
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor, names_steam_company
from backend.tests.adapters.parsers.test_docx_parser import _docx, _p, _table
from backend.tests.services.test_stationary_table_gaps import TARGETS, read_rows, read_text

PLANT = "Plant propane log 2025"


def _qty(got: list[dict]) -> list[float]:
    return sorted(r["quantity"] for r in got)


# --- A1 title against column ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("title, header", [("Warehouse - LPG", "Diesel (gal)"), ("Warehouse - Propane", "Natural gas (therms)"),
                                           ("Plant diesel log 2025", "Propane (gal)")])
def test_a_title_and_a_column_that_name_different_fuels_are_held(title: str, header: str) -> None:
    assert read_rows([["Month", header], ["Jan 2025", 1200], ["Feb 2025", 1000]], title=title) == []


def test_a_title_and_a_column_that_agree_are_read() -> None:
    got = read_rows([["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title="Warehouse - LPG")
    assert _qty(got) == [1000.0, 1200.0] and {r["fuel"] for r in got} == {"propane"}


def test_only_the_column_naming_a_fuel_is_read() -> None:
    got = read_rows([["Month", "Diesel (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title="Warehouse log 2025")
    assert _qty(got) == [1000.0, 1200.0] and {r["fuel"] for r in got} == {"diesel"}


def test_only_the_title_naming_a_fuel_is_read() -> None:
    got = read_rows([["Month", "Usage (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title="Warehouse - LPG")
    assert _qty(got) == [1000.0, 1200.0] and {r["fuel"] for r in got} == {"propane"}


# --- A2 forklift in a title or a first header line ------------------------------------------------------------------------------
@pytest.mark.parametrize("title", ["Forklift propane log 2025", "Forklift fuel - propane 2025", "Fleet propane usage 2025"])
def test_a_title_that_says_forklift_or_fleet_is_not_stationary(title: str) -> None:
    assert read_rows([["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title=title) == []


def test_a_two_line_header_that_says_forklift_is_not_stationary() -> None:
    assert read_rows([["", "Forklift"], ["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title=PLANT) == []
    assert read_rows([["Forklift", None], ["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title=PLANT) == []


def test_a_two_line_header_with_a_boiler_group_still_reads() -> None:
    got = read_rows([["", "Boiler"], ["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title=PLANT)
    assert _qty(got) == [1000.0, 1200.0]


def test_a_vehicle_word_inside_another_word_does_not_hold() -> None:
    got = read_rows([["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title="Fleetwood Dairy propane log 2025")
    assert _qty(got) == [1000.0, 1200.0]


# --- A3 a steam-named supplier --------------------------------------------------------------------------------------------------
_THERMS = "Account 8812-001\nService period 01/05/2025 - 02/04/2025\nUsage 1,200 therms\nTotal due $900.00\n"


def test_a_steam_company_on_a_therms_only_bill_is_not_gas() -> None:
    assert read_text("Downtown Steam LLC\n" + _THERMS) == []
    assert read_text("Supplier: Downtown Steam LLC\n" + _THERMS) == []


def test_a_gas_company_on_a_therms_only_bill_still_reads() -> None:
    assert [r["fuel"] for r in read_text("Downtown Gas LLC\n" + _THERMS)] == ["natural_gas"]


def test_a_steam_street_is_no_steam_company() -> None:
    assert not names_steam_company("5 Steam Plant Rd, Fresno CA")
    assert names_steam_company("Downtown Steam LLC") and names_steam_company("Supplier: ACME Steam Co.")
    assert [r["quantity"] for r in read_text("Valley Utility\nService Address: 5 Steam Plant Rd, Fresno CA\n" + _THERMS)] == [120.0]


# --- A4 Word rows that name a forklift or fleet fuel ---------------------------------------------------------------------------
def _docx_quantities(tmp_path: Path, body: str) -> list[float]:
    out = DocxParser().parse(_docx(tmp_path, body), "D", "R")
    outcome = StationaryCombustionExtractor().extract(out, TARGETS, "EV-1")
    return [float(c["normalized_value"]) for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


@pytest.mark.parametrize("label", ["Forklift propane", "Fleet diesel"])
def test_a_word_row_naming_a_forklift_after_a_figure_row_is_a_data_row(tmp_path: Path, label: str) -> None:
    rows = [["Fuel", "Gallons"], ["Boiler propane", "300"], [label, "see invoice"], ["Boiler propane", "280"]]
    assert _docx_quantities(tmp_path, _p("Plant fuel 2025") + _table(rows)) == [300.0]


def test_a_word_header_that_names_a_forklift_is_still_held(tmp_path: Path) -> None:
    rows = [["Forklift propane", "Delivered"], ["Jan 2025", "300"], ["Feb 2025", "280"]]
    assert _docx_quantities(tmp_path, _p("Propane delivery 2025") + _table(rows)) == []


# --- A5 forklift cylinders beside a boiler column --------------------------------------------------------------------------------
@pytest.mark.parametrize("order", ["cylinders_last", "cylinders_first"])
def test_a_forklift_cylinder_count_beside_a_boiler_column_reads_the_boiler(order: str) -> None:
    head = ["Month", "Boiler propane (gal)", "Forklift propane cylinders"]
    rows = [head, ["Jan 2025", 300, 12], ["Feb 2025", 280, 10]]
    if order == "cylinders_first":
        rows = [[r[0], r[2], r[1]] for r in rows]
    got = read_rows(rows, title=PLANT)
    assert _qty(got) == [280.0, 300.0]  # the boiler once each, the 12 and 10 cylinders never
    assert [r["start"] for r in got] == ["2025-01-01", "2025-02-01"]


def test_a_forklift_fuel_quantity_beside_a_boiler_column_is_still_held() -> None:
    rows = [["Month", "Boiler propane (gal)", "Forklift propane (gal)"], ["Jan 2025", 300, 100], ["Feb 2025", 280, 90]]
    assert read_rows(rows, title=PLANT) == []


# --- A6 a month label with a Days column -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("rows", [
    [["Month", "Days", "Propane (gal)"], ["Jan 2025", 31, 300], ["Feb 2025", 28, 280]],
    [["Month", "Propane (gal)", "Days"], ["January 2025", 300, 31], ["February 2025", 280, 28]],
    [["Month", "Billing days", "Propane (gal)"], ["Jan 2025", 31, 300], ["Feb 2025", 28, 280]],
])
def test_a_month_still_dates_its_row_beside_a_days_column(rows: list[list]) -> None:
    got = read_rows(rows, title=PLANT)
    assert [(r["quantity"], r["start"]) for r in got] == [(300.0, "2025-01-01"), (280.0, "2025-02-01")]


def test_a_table_without_a_days_column_is_dated_as_before() -> None:
    got = read_rows([["Month", "Propane (gal)"], ["Jan 2025", 300], ["Feb 2025", 280]], title=PLANT)
    assert [(r["quantity"], r["start"]) for r in got] == [(300.0, "2025-01-01"), (280.0, "2025-02-01")]
