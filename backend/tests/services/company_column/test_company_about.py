"""What a table of the company's workbook is about is decided by its structure (tab, title, category cells, column names),
never by a supplier, a site or a note; a doubtful table gives nothing, and a table read in part gives no total (review of
2daf1d35, 29 Dec: a fleet's diesel stood on the stationary line, and a dropped row turned a part into the total)."""

from __future__ import annotations

import time
from typing import Any

import pytest

from backend.app.services.company_column import rules
from backend.app.services.company_column.rules import LineRef
from backend.tests.services.company_column.test_company_column_rules import grid_of

DIESEL = LineRef("diesel", "bay", ("Bay Terminal",), "Distillate Fuel Oil No. 2", "gal")
GAS = LineRef("gas", "bay", ("Bay Terminal",), "Natural Gas", "therm")
PROPANE = LineRef("propane", "north", ("North Plant",), "Propane", "gal")
NORTH = LineRef("north", "north", ("North Plant",), "Natural Gas", "therm")
OFFICE = LineRef("office", "office", ("Fleet Street Office",), "Distillate Fuel Oil No. 2", "gal")
LINES = (DIESEL, GAS, PROPANE, NORTH, OFFICE)
HEAD = ["Facility", "Fuel", "Quantity", "Unit"]
ROW = ["Bay Terminal", "Diesel", 300, "gal"]
Rows = list[list[Any]]


def activity(sheets: dict[str, Rows], key: str = "diesel") -> dict[str, Any]:
    found = rules.locate(grid_of(sheets), LINES, 2025).line(key).found
    return {k.removeprefix("activity."): f.value for k, f in found.items() if k.startswith("activity.")}


def titled(title: str, *rows: list[Any], head: tuple[str, ...] = ("Supplier", "Month", "Gallons")) -> Rows:
    return [[title], [], list(head), *rows]


# --- 1. a part is never the total ---
@pytest.mark.parametrize("head, first, second", [
    ("Supplier", "Harbor Oil", "Fleet Fuels Inc"), ("Notes", "tank 1", "truck delivery"), ("Vendor", "Truck Stop Oil", "Harbor Oil")])
def test_a_supplier_or_a_note_never_drops_a_row(head: str, first: str, second: str) -> None:
    rows = [["Stationary combustion"], [], [*HEAD, head], [*ROW, first], ["Bay Terminal", "Diesel", 50, "gal", second]]
    assert activity({"Stationary": rows}) == {"record.1": 300, "record.2": 50}


def test_a_doubtful_row_leaves_the_whole_line_unsaid() -> None:
    rows = [["Scope 1"], [], ["Facility", "Asset", "Fuel", "Quantity", "Unit"], ["Bay Terminal", "Generator", "Diesel", 300, "gal"],
            ["Bay Terminal", "Truck wash", "Diesel", 50, "gal"]]
    assert activity({"Scope 1": rows}) == {}


def test_a_row_that_names_two_sites_leaves_both_unsaid() -> None:
    rows = [["Stationary combustion"], [], ["Facility", "Sent to", "Fuel", "Quantity", "Unit"], ["Bay Terminal", None, "Diesel", 300, "gal"],
            ["Bay Terminal", "Fleet Street Office", "Diesel", 50, "gal"]]
    assert activity({"Stationary": rows}) == {} and activity({"Stationary": rows}, "office") == {}


# --- 2. a vehicle table is not read ---
@pytest.mark.parametrize("name", ["Fleet", "Vans", "Mobile Diesel", "Scope 1 - Mobile", "Transportation", "Motor pool", "Autos",
                                  "Mobile Comb", "Forklifts", "Tractors"])
def test_a_vehicle_tab_is_not_read_by_rows_columns_or_title(name: str) -> None:
    by_columns = [["Item", "Bay Terminal", None], [None, "Diesel", "Natural gas"], ["Quantity (gal)", 700, 1]]
    assert activity({name: [["Fuel"], [], HEAD, ROW]}) == {}
    assert activity({name: [["Fuel"], [], *by_columns]}) == {}
    assert activity({name: titled("Diesel, Bay Terminal", ["Oil Co", "Jan 2025", 700], ["Total", None, 700])}) == {}


@pytest.mark.parametrize("title", ["Company vehicles, all facilities", "Fleet fuel by facility", "Mobile combustion"])
def test_a_vehicle_title_is_not_read(title: str) -> None:
    assert activity({"Fuel": [[title], [], HEAD, ROW]}) == {}


def test_a_vehicle_id_column_or_a_merged_mobile_category_is_not_read() -> None:
    assert activity({"Fuel": [["Fuel"], [], ["Vehicle ID", *HEAD], ["V-1", *ROW]]}) == {}
    rows = [["Scope 1"], [], ["Category", *HEAD], ["Stationary combustion", "Bay Terminal", "Natural gas", 90, "therm"], [None, *ROW],
            ["Mobile combustion", "Bay Terminal", "Gasoline", 9, "gal"], [None, "Bay Terminal", "Diesel", 700, "gal"]]
    assert activity({"Scope 1": rows}) == {"total": 300}
    assert activity({"Scope 1": [*rows[:4], *rows[5:]]}) == {}


@pytest.mark.parametrize("above", [
    [["Vehicle fuel"], [], [], [2025], []], [["Vehicle fuel"], ["Prepared by", "J. Doe"], []], [["Company vehicles"], ["Period", 2025], ["Fuel"], []]])
def test_a_vehicle_heading_counts_above_a_year_or_a_name(above: Rows) -> None:
    assert activity({"Fuel": [*above, HEAD, ROW]}) == {}


# --- 3. a genuine table is read ---
@pytest.mark.parametrize("sheets", [
    {"Diesel": [["Diesel"], ["Vehicle fuel is reported on the Fleet tab"], [], HEAD, ROW]},
    {"Fuel": [["Fuel use, excludes company vehicles"], [], HEAD, ROW]},
    {"Fuel": [["Fuel"], ["Delivered by truck"], [], HEAD, ROW]},
], ids=["elsewhere", "excludes", "delivered"])
def test_a_note_about_vehicles_does_not_drop_a_stationary_table(sheets: dict[str, Rows]) -> None:
    assert activity(sheets) == {"total": 300}


def test_the_companys_name_in_a_title_raises_no_doubt_and_an_unknown_word_does() -> None:
    grid = grid_of({"Sheet1": [["Zephyrine Mills Inc. 2025 fuel use"], [], HEAD, ROW]})
    assert "activity.total" in rules.locate(grid, LINES, 2025, client="Zephyrine Mills Inc.").line("diesel").found
    assert "activity.total" not in rules.locate(grid, LINES, 2025).line("diesel").found


def test_a_site_or_a_supplier_named_like_a_fleet_is_read() -> None:
    assert activity({"Fuel": [["Fuel"], [], HEAD, ["Fleet Street Office", "Diesel", 40, "gal"]]}, "office") == {"total": 40}
    rows = titled("Stationary diesel, Bay Terminal", ["Fleet Fuels", "Jan 2025", 40], ["Total", None, 40])
    assert activity({"Diesel": rows}) == {"total": 40, "record.1": 40}


# --- 8. totals and records ---
MONTHS = ("Meter", "Month", "Therms")


def test_a_total_in_the_second_column_and_an_annual_row_are_totals() -> None:
    second = titled("Natural gas, North Plant", ["M1", "Jan 2025", 90], ["M1", "Feb 2025", 10], ["M1", "Total", 100], head=MONTHS)
    annual = titled("Natural gas, North Plant", ["Jan 2025", 90], ["Feb 2025", 10], ["Annual", 100], head=("Month", "Therms", "CO2 (kg)"))
    for rows in (second, annual):
        assert activity({"NG": rows}, "north") == {"total": 100, "record.1": 90, "record.2": 10}


def test_a_natural_gas_total_is_not_a_record() -> None:
    rows = [["Stationary"], [], HEAD, *(["North Plant", f, q, "therm"] for f, q in (
        ("Natural gas", 90), ("Natural gas", 10), ("Natural gas total", 100)))]
    assert activity({"Stationary": rows}, "north") == {"total": 100, "record.1": 90, "record.2": 10}


def test_a_second_number_column_in_the_same_unit_is_not_a_record() -> None:
    def table(other: str) -> Rows:
        return titled("Natural gas, North Plant", ["Jan 2025", 90, 500], ["Feb 2025", 10, 500], ["Total", 100, 1000],
                      head=("Month", "Therms billed", other))

    for other in ("Contract volume (therms)", "2024 therms"):
        assert activity({"NG": table(other)}, "north") == {"total": 100, "record.1": 90, "record.2": 10}
    assert activity({"NG": table("Therms used")}, "north") == {}  # which of the two is the use is not said


def test_two_fuels_stacked_in_one_tab_are_both_read() -> None:
    gas = titled("Natural gas", ["Jan 2025", 90, 1], ["Total", 90, 1], head=("Month", "Therms", "CO2 (kg)"))
    propane = titled("Propane", ["Jan 2025", 7, 1], ["Total", 7, 1], head=("Month", "Gallons", "CO2 (kg)"))
    for between in ([], [[]]):
        sheets = {"North Plant": [*gas, *between, *propane]}
        assert (activity(sheets, "north")["total"], activity(sheets, "propane")["total"]) == (90, 7)


def test_a_site_a_title_leaves_out_does_not_get_the_figures() -> None:
    rows = titled("Natural gas (excludes Bay Terminal)", ["Jan 2025", 90, 1], ["Total", 90, 1], head=("Month", "Therms", "CO2 (kg)"))
    assert activity({"North Plant": rows}, "gas") == {} and activity({"North Plant": rows}, "north")["total"] == 90
    assert activity({"Gas": rows}, "gas") == {}


def test_two_tables_side_by_side_are_two_tables() -> None:
    rows = [["Stationary combustion", None, None, None, None, "Company vehicles"], [], [*HEAD, None, *HEAD],
            [*ROW, None, "Bay Terminal", "Diesel", 700, "gal"]]
    assert activity({"Scope 1": rows}) == {"total": 300}


# --- 6. speed ---
def test_reading_grows_with_the_rows_and_not_with_their_square() -> None:
    def seconds(n: int) -> float:
        grid = grid_of({"Fuel": [["Stationary combustion"], [], HEAD, ROW], "Readings": [[i, 1, 2, 3] for i in range(n)]})
        started = time.process_time()
        rules.locate(grid, LINES, 2025)
        return time.process_time() - started

    seconds(100)
    small, large = min(seconds(1000) for _ in range(3)), seconds(8000)
    assert large < small * 8 * 3  # eight times the rows; 64 times when it grew with the square
