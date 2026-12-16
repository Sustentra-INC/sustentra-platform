"""Finish of the stationary reader (MVP-442), with the fixes of the independent review (round 1). All data is invented.

One check judges every table the same way, whatever the format (xlsx, csv, docx, pdf, text): the title lines over it, the header
over its quantity column and the label cells of its own row each say a use (forklift or fleet, against boiler or generator) and a
fuel. Different fuels hold the document; a forklift or fleet title or header holds it; a forklift or fleet row is left out.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.stationary_combustion_extractor import (
    StationaryCombustionExtractor,
    names_gas_fuel,
    names_steam_company,
)
from backend.tests.services._finish_formats import FORMATS, TARGETS, build, read
from backend.tests.services.test_stationary_table_gaps import read_rows, read_text

import tempfile
from pathlib import Path

PLANT = "Plant propane log 2025"
MONTHS = [["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]]
READ = [(1000.0, "propane"), (1200.0, "propane")]


def _parsed(kind: str, grid: list[list[Any]]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        return build(kind, grid, Path(tmp))


def held(grid: list[list[Any]], formats: tuple[str, ...] = FORMATS) -> None:
    for kind in formats:
        got = read(kind, grid)
        assert got["recs"] == [], f"{kind} read {got['recs']}"


def reads(grid: list[list[Any]], expected: list[tuple[float, str]], formats: tuple[str, ...] = FORMATS) -> None:
    for kind in formats:
        got = read(kind, grid)
        assert got["recs"] == expected, f"{kind} read {got['recs']} ({got['halt']})"


def never(grid: list[list[Any]], forbidden: set[float], formats: tuple[str, ...] = FORMATS) -> None:
    for kind in formats:
        got = read(kind, grid)
        assert not {q for q, _ in got["recs"]} & forbidden, f"{kind} read {got['recs']}"


# --- 1. a title against a column: different fuels hold, in every format --------------------------------------------------------
@pytest.mark.parametrize("title, header", [("Warehouse - LPG", "Diesel (gal)"), ("Warehouse - Propane", "Natural gas (therms)"),
                                           ("Plant diesel log 2025", "Propane (gal)")])
def test_a_title_and_a_column_that_name_different_fuels_are_held(title: str, header: str) -> None:
    held([[title], ["Month", header], ["Jan 2025", 1200], ["Feb 2025", 1000]])


def test_a_two_line_header_against_the_title_is_held() -> None:
    held([["Warehouse - LPG"], ["", "Diesel"], ["Month", "(gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]])


def test_a_title_and_a_column_that_agree_are_read() -> None:
    reads([["Warehouse - LPG"], ["Month", "Propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], READ)


def test_only_the_column_naming_a_fuel_is_read() -> None:
    reads([["Warehouse log 2025"], ["Month", "Diesel (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]],
          [(1000.0, "diesel"), (1200.0, "diesel")])


def test_only_the_title_naming_a_fuel_is_read() -> None:
    reads([["Warehouse - LPG"], ["Month", "Usage (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], READ)


def test_a_title_naming_two_fuels_over_a_column_of_one_is_read() -> None:
    reads([["Propane and diesel log 2025"], ["Month", "Diesel (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]],
          [(1000.0, "diesel"), (1200.0, "diesel")], ("xlsx", "csv"))


def test_a_fuel_oil_grade_is_the_same_fuel_as_fuel_oil() -> None:
    got = read_rows([["Month", "Heating oil No. 2 (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]], title="Boiler fuel oil log 2025")
    assert sorted(r["quantity"] for r in got) == [1000.0, 1200.0]


def test_a_heat_unit_alone_is_no_fuel_to_compare() -> None:
    outcome = StationaryCombustionExtractor().extract(
        _parsed("xlsx", [["Propane usage 2025"], ["Month", "Therms"], ["Jan 2025", 120], ["Feb 2025", 100]]), TARGETS, "EV-1")
    assert "natural gas" not in ((outcome.halt_reason or {}).get("message") or "").lower()  # no conflict with a fuel no one named


# --- 2. forklift or fleet in a title or a header line, in every format ---------------------------------------------------------
@pytest.mark.parametrize("title", ["Forklift propane log 2025", "Forklift fuel - propane 2025", "Fleet propane usage 2025",
                                   "Hi-lo propane log 2025", "Hi lo propane usage 2025", "Pallet jack propane usage 2025",
                                   "Material handling propane log 2025", "Fleet fuel log 2025"])
def test_a_title_that_says_forklift_or_fleet_is_not_stationary(title: str) -> None:
    held([[title]] + MONTHS)


def test_a_two_line_header_that_says_forklift_is_not_stationary() -> None:
    held([["Plant log 2025"], ["", "Forklift"]] + MONTHS)
    held([["Plant log 2025"], ["Forklift"]] + MONTHS)


def test_a_figure_row_between_the_title_and_the_header_does_not_hide_the_title() -> None:
    held([["Forklift propane log"], ["Account", "4471882"]] + MONTHS)


def test_a_title_with_many_note_lines_under_it_still_counts() -> None:
    held([["Forklift propane log"], ["Site: North"], ["Prepared by: A"], ["Notes: none"], ["Units: gal"], ["Checked"]] + MONTHS)


def test_a_two_line_header_with_a_boiler_group_still_reads() -> None:
    reads([["Plant log 2025"], ["", "Boiler"]] + MONTHS, READ, ("xlsx", "csv"))


def test_a_boiler_row_or_header_beside_a_forklift_title_is_kept() -> None:
    reads([["Forklift and boiler propane log 2025"], ["Month", "Boiler propane (gal)"], ["Jan 2025", 1200], ["Feb 2025", 1000]],
          READ, ("xlsx", "csv"))


# --- 2b. what is no forklift use -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("title", [
    "Sparkle Car Wash - propane 2025", "Interstate Truck Stop - propane 2025", "Vehicle maintenance garage - propane 2025",
    "Fleet Feet Inc - propane 2025", "Boiler propane 2025 (excludes forklifts)", "Propane 2025 not including fleet",
    "Bulk propane - delivered by tank truck", "Propane deliveries by truck 2025", "Propane truck delivery log 2025",
])
def test_a_vehicle_word_that_is_no_use_does_not_hold(title: str) -> None:
    reads([[title]] + MONTHS, READ)


def test_a_vehicle_garage_heating_bill_is_stationary() -> None:
    got = read_rows([["Month", "Therms"], ["Jan 2025", 120], ["Feb 2025", 100]], title="Sparkle Car Wash - natural gas 2025")
    assert sorted(r["quantity"] for r in got) == [10.0, 12.0]


# --- 3. a steam-named supplier, not a steam-named customer ---------------------------------------------------------------------
_THERMS = "Account 8812-001\nService period 01/05/2025 - 02/04/2025\nUsage 1,200 therms\nTotal due $900.00\n"


@pytest.mark.parametrize("head", ["Downtown Steam LLC\n", "Supplier: Downtown Steam LLC\n", "Remit to: ACME Steam Co.\n"])
def test_a_steam_supplier_on_a_therms_only_bill_is_not_gas(head: str) -> None:
    assert read_text(head + _THERMS) == []


@pytest.mark.parametrize("head", ["Customer: Downtown Steam Cleaning LLC\n", "Bill to: Steam Plant Co\n", "Customer: Steam Cafe Inc\n"])
def test_a_steam_named_customer_leaves_a_gas_bill_alone(head: str) -> None:
    assert [r["quantity"] for r in read_text("Valley Gas Co\n" + head + _THERMS)] == [120.0]
    assert [r["quantity"] for r in read_text(head + "Service Address: 12 Main St\n" + _THERMS)] == [120.0]


def test_a_gas_company_on_a_therms_only_bill_still_reads() -> None:
    assert [r["fuel"] for r in read_text("Downtown Gas LLC\n" + _THERMS)] == ["natural_gas"]


@pytest.mark.parametrize("line", ["Greenhouse gas surcharge included", "In case of gas leak call 911", "Customer: Gas Works Brewing"])
def test_a_gas_word_that_is_no_fuel_does_not_excuse_a_steam_supplier(line: str) -> None:
    assert read_text("Downtown Steam LLC\n" + line + "\n" + _THERMS) == []


@pytest.mark.parametrize("line", ["Natural gas service", "Gas usage this period", "Gas meter 77", "Supplier: Valley Gas Co"])
def test_a_gas_fuel_mention_excuses_a_steam_company_name(line: str) -> None:
    assert [r["quantity"] for r in read_text("Downtown Steam LLC\n" + line + "\n" + _THERMS)] == [120.0]


def test_the_party_rules() -> None:
    assert names_steam_company("Downtown Steam LLC", letterhead=True) and not names_steam_company("Downtown Steam LLC")
    assert names_steam_company("Supplier: ACME Steam Co.")
    assert not names_steam_company("Customer: Downtown Steam Cleaning LLC", letterhead=True)
    assert not names_steam_company("Bill to: Steam Plant Co") and not names_steam_company("5 Steam Plant Rd")
    assert names_gas_fuel("Natural gas service") and names_gas_fuel("Valley Gas Co", letterhead=True)
    assert not names_gas_fuel("Greenhouse gas surcharge") and not names_gas_fuel("gas leak 911") and not names_gas_fuel("Customer: Gas Works")


# --- 4. a Word table that names a forklift or fleet fuel: held as at base, never filed as stationary ---------------------------------
@pytest.mark.parametrize("label", ["Forklift propane", "Fleet diesel"])
def test_a_text_row_after_a_figure_row_is_not_a_reason_to_file_a_forklift_table_as_stationary(label: str) -> None:
    held([["Plant fuel 2025"], [label, "Delivered"], ["Jan 2025", 100], ["Feb 2025", 90]])
    held([["Month", "Boiler propane (gal)"], ["Jan 2025", 300], ["Feb 2025", 280], [label, "Delivered"], ["Jan 2025", 100], ["Feb 2025", 90]])
    held([["Plant fuel 2025"], ["Account", "445566"], [label, "Delivered"], ["Jan 2025", 100], ["Feb 2025", 90]])


# --- 5. forklift cylinders beside a boiler column ---------------------------------------------------------------------------------
@pytest.mark.parametrize("order", ["cylinders_last", "cylinders_first"])
def test_a_forklift_cylinder_count_beside_a_boiler_column_reads_the_boiler(order: str) -> None:
    rows = [["Month", "Boiler propane (gal)", "Forklift propane cylinders"], ["Jan 2025", 300, 12], ["Feb 2025", 280, 10]]
    if order == "cylinders_first":
        rows = [[r[0], r[2], r[1]] for r in rows]
    got = read_rows(rows, title=PLANT)
    assert sorted(r["quantity"] for r in got) == [280.0, 300.0]
    assert [r["start"] for r in got] == ["2025-01-01", "2025-02-01"]


def test_a_forklift_fuel_quantity_beside_a_boiler_column_is_still_held() -> None:
    assert read_rows([["Month", "Boiler propane (gal)", "Forklift propane (gal)"], ["Jan 2025", 300, 100], ["Feb 2025", 280, 90]], title=PLANT) == []


# --- 6. a month label with a Days column ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rows", [
    [["Month", "Days", "Propane (gal)"], ["Jan 2025", 31, 300], ["Feb 2025", 28, 280]],
    [["Month", "Propane (gal)", "Days"], ["January 2025", 300, 31], ["February 2025", 280, 28]],
    [["Month", "Billing days", "Propane (gal)"], ["Jan 2025", 31, 300], ["Feb 2025", 28, 280]],
    [["Month", "No. of days", "Propane (gal)"], ["Jan 2025", 31, 300], ["Feb 2025", 28, 280]],
])
def test_a_month_still_dates_its_row_beside_a_days_column(rows: list[list]) -> None:
    got = read_rows(rows, title=PLANT)
    assert [(r["quantity"], r["start"]) for r in got] == [(300.0, "2025-01-01"), (280.0, "2025-02-01")]


# --- 7. the label of a row says its use and its fuel -----------------------------------------------------------------------------
_ROWS = [["Plant fuel 2025"], ["Use", "Gallons"], ["Forklift propane", 300], ["Fleet diesel", 280], ["Boiler propane", 100]]


def test_forklift_and_fleet_rows_are_left_out_and_the_boiler_row_is_read() -> None:
    reads(_ROWS, [(100.0, "propane")], ("xlsx", "csv"))
    never(_ROWS, {300.0, 280.0})  # (a Word, PDF or text table of two columns is not read at all, as before)


def test_a_fleet_diesel_row_is_never_typed_as_propane() -> None:
    for kind in FORMATS:
        assert (280.0, "propane") not in read(kind, _ROWS)["recs"]


def test_rows_with_a_use_column_and_a_fuel_column() -> None:
    grid = [["Plant fuel 2025"], ["Use", "Fuel", "Gallons"], ["Forklifts", "Propane", 300], ["Fleet", "Diesel", 280], ["Boiler", "Propane", 100]]
    reads(grid, [(100.0, "propane")], ("xlsx", "csv"))
    never(grid, {300.0, 280.0})


def test_a_row_naming_another_fuel_than_the_title_holds() -> None:
    held([["Plant propane log 2025"], ["Use", "Gallons"], ["Generator diesel", 280], ["Boiler propane", 100]], ("xlsx", "csv"))


def test_the_row_fuel_beats_the_first_row_of_the_document() -> None:
    reads([["Plant fuel 2025"], ["Use", "Gallons"], ["Boiler diesel", 280], ["Boiler propane", 100]],
          [(100.0, "propane"), (280.0, "diesel")], ("xlsx", "csv"))


def test_a_table_of_forklift_or_fleet_rows_only_is_held() -> None:
    held([["Plant fuel 2025"], ["Use", "Gallons"], ["Forklift propane", 300], ["Forklift propane", 280]], ("xlsx", "csv"))
    held([["Plant fuel 2025"], ["Use", "Gallons"], ["Forklift propane", 300], ["Fleet diesel", 280]], ("xlsx", "csv"))
    held([["Month", "Fuel", "Use", "Gallons"], ["Jan 2025", "Propane", "Forklift cylinders (LPG)", 300],
          ["Feb 2025", "Propane", "Forklift cylinders (LPG)", 280]], ("xlsx", "csv"))


def test_a_table_of_boiler_rows_only_is_read() -> None:
    reads([["Plant fuel 2025"], ["Use", "Gallons"], ["Boiler propane", 300], ["Boiler propane", 280]],
          [(280.0, "propane"), (300.0, "propane")], ("xlsx", "csv"))


def test_the_hold_of_a_forklift_only_table_gives_a_reason() -> None:
    parsed = _parsed("csv", [["Plant fuel 2025"], ["Use", "Gallons"], ["Forklift propane", 300], ["Forklift propane", 280]])
    outcome = StationaryCombustionExtractor().extract(parsed, TARGETS, "EV-1")
    assert outcome.halt_reason is not None and "forklift" in outcome.halt_reason["message"].lower()


# --- 8. the work is linear -------------------------------------------------------------------------------------------------------------
def test_the_table_check_does_a_linear_amount_of_work(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}
    original = StationaryCombustionExtractor._is_data_row

    def counted(self: StationaryCombustionExtractor, row: Any) -> bool:
        calls["n"] += 1
        return original(self, row)

    monkeypatch.setattr(StationaryCombustionExtractor, "_is_data_row", counted)
    months = [["Month", "Propane (gal)"]] + [[f"{1 + i % 12:02d}/{2000 + i // 12}", 100 + i % 50] for i in range(2000)]
    read("csv", [["Plant propane log"]] + months)
    assert calls["n"] < 8 * 2000  # a call per row and a few per table, never a call per row for every row
