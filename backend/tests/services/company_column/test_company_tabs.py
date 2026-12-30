"""A workbook with a tab per fuel or site, whose title names the line, and a fleet tab beside them (28 Dec: a stationary
diesel line showed the fleet's diesel as its company total, and "Read workbook" filled only Step 1 of such a workbook)."""

from __future__ import annotations

from functools import partial
from typing import Any

import pytest

from backend.app.services.company_column import ai, column, rules
from backend.app.services.company_column.rules import LineRef
from backend.app.services.company_column.values import LineLocated, Located
from backend.tests.services.company_column.test_company_column_rules import grid_of

DIESEL = LineRef("diesel", "company", ("Company-wide", "company"), "Distillate Fuel Oil No. 2", "gal")
GAS = LineRef("gas", "north", ("North Plant",), "Natural Gas", "MMBtu")
SOUTH = LineRef("south", "south", ("South Plant",), "Natural Gas", "MMBtu")
LINES = (DIESEL, GAS, SOUTH)
UNITS = ["CO2 factor", "CO2 unit", "CH4 factor", "CH4 unit"]
HEAD = ["Source", "Gallons", *UNITS, "CO2 (kg)", "CH4 (kg)", "CO2e (metric tons)"]
STATED = [10.21, "kg CO2 per gallon", 0.41, "g CH4 per gallon"]
FACTORS = [["Emission factors"], [], ["Source", "Unit of activity", *UNITS],
           ["Natural gas", "MMBtu", 53.06, "kg CO2 per MMBtu", 1, "g CH4 per MMBtu"],
           ["Diesel, vehicles", "gallon", *STATED], ["Diesel, stationary", "gallon", *STATED],
           [], ["Conversion", "Value", "Unit"], ["Therms to MMBtu", 0.1, "MMBtu per therm"]]


def stationary(gallons: float = 300, title: str = "Diesel in stationary equipment, company-wide") -> list[list[Any]]:
    return [[title], ["From site logs."], [], HEAD,
            ["Company-wide total", gallons, *STATED, round(gallons * 10.21, 6), round(gallons * 0.41 / 1000, 6), round(gallons * 0.01022148, 6)]]


def fleet(title: str = "Company vehicles, company-wide") -> list[list[Any]]:
    return [[title], [], HEAD, ["Gasoline, company-wide total", 90, 8.78, "kg CO2 per gallon", "n/a", None, 790.2, 0, 0.7902],
            ["Diesel, company-wide total", 700, 10.21, "kg CO2 per gallon", "n/a", None, 7147, 0, 7.147]]


def months(place: str = "North Plant", therms: tuple[float, ...] = (1000, 2000)) -> list[list[Any]]:
    def row(label: list[Any], t: float) -> list[Any]:
        return [*label, t, t / 10, t * 5.306, t / 10000, round(t * 0.0053088, 6)]

    return [[f"Natural gas, {place}"], ["Therms billed, from supplier records."], [],
            ["Supplier", "Period start", "Period end", "Therms billed", "MMBtu", "CO2 (kg)", "CH4 (kg)", "CO2e (metric tons)"],
            *(row(["Gas Co", f"2025-0{n}-01", f"2025-0{n}-28"], t) for n, t in enumerate(therms, start=1)),
            row(["Total", None, None], sum(therms))]


def read(**sheets: list[list[Any]]) -> Located:
    return rules.locate(grid_of({name.replace("_", " "): rows for name, rows in sheets.items()}), LINES, 2025)


def values(line: LineLocated) -> dict[str, tuple[Any, str | None, str, str]]:
    return {k: (f.value, f.unit, f.sheet, f.cell) for k, f in line.found.items() if k != "identity"}


@pytest.mark.parametrize("name, title", [("Fleet", "Company vehicles, company-wide"), ("Fleet", "Diesel and gasoline"),
                                         ("Cars", "Company-wide fuel"), ("Fuel", "Mobile combustion"), ("Mobile", "Fuel")])
def test_a_fleets_diesel_is_never_the_stationary_lines(name: str, title: str) -> None:
    alone = read(**{name: fleet(title), "Factors": FACTORS})
    assert alone.line("diesel").found == {} and alone.line("diesel").ambiguous == {}
    both = read(**{name: fleet(title), "Stationary_Diesel": stationary(), "Factors": FACTORS})
    assert values(both.line("diesel"))["activity.total"] == (300.0, "gal", "Stationary Diesel", "B5")


def test_a_site_or_a_mixed_table_named_like_a_vehicle_is_still_read() -> None:
    depot = LineRef("depot", "depot", ("Truck Depot",), "Natural Gas", "therm")
    rows = [["Facility", "Fuel", "Quantity", "Unit"], ["Truck Depot", "Natural gas", 50, "therm"]]
    grid = grid_of({"Fuel": rows, "Other": [["Fuel used in facilities and vehicles"], *rows]})
    assert [f for f in rules.locate(grid_of({"Fuel": rows}), [depot]).line("depot").found] == ["identity", "activity.total"]
    assert rules.locate(grid, [depot]).line("depot").ambiguous  # both tables are read, and state the same


def test_a_tab_for_the_line_fills_every_step() -> None:
    found = values(read(Stationary_Diesel=stationary(), Factors=FACTORS).line("diesel"))
    assert found == {
        "activity.total": (300.0, "gal", "Stationary Diesel", "B5"),
        "ef.CO2": (10.21, "kg/gal", "Factors", "C6"), "ef.CH4": (0.41, "g/gal", "Factors", "E6"),  # not the vehicles' row
        "mass.CO2": (3063.0, "kg", "Stationary Diesel", "G5"), "mass.CH4": (0.123, "kg", "Stationary Diesel", "H5"),
        "sum_co2e": (3.066444, "t CO2e", "Stationary Diesel", "I5")}


def test_monthly_records_with_a_total_the_listed_conversion_and_the_factor_that_gives_the_mass() -> None:
    summary = [["GHG inventory summary, 2025"], [], ["Source", "CO2 (t)", "CO2e (t)"], ["Natural gas, North Plant", 15.918, 15.93]]
    both = read(Gas_North=months(), Gas_South=months("South Plant", (10, 20)), Factors=FACTORS, Summary=summary)
    found = values(both.line("gas"))
    assert found["activity.record.1"][:2] == (1000.0, "therm") and found["activity.record.2"][:2] == (2000.0, "therm")
    assert both.line("gas").found["activity.record.2"].period == {"text": "2025-02-01 – 2025-02-28", "start": "2025-02-01",
                                                                  "end": "2025-02-28"}
    assert found["activity.total"] == (3000.0, "therm", "Gas North", "D7")
    assert found["unit_conversion"] == (0.1, "MMBtu/therm", "Factors", "B9")
    assert found["activity.converted"][:2] == (300.0, "MMBtu")
    assert found["ef.CO2"] == (53.06, "kg/MMBtu", "Factors", "C4") and found["ef.CH4"][:2] == (1.0, "g/MMBtu")
    assert found["mass.CO2"] == (15918.0, "kg", "Gas North", "F7")  # the summary's 15.918 t is the same figure
    assert values(both.line("south"))["activity.total"][0] == 30.0


def records(line: LineLocated) -> list[Any]:
    return [f.value for k, f in line.found.items() if k.startswith("activity.record.")]


@pytest.mark.parametrize("label", ["Q1 subtotal", "Sub-total", "Average", "Change vs prior year", None])
def test_a_row_that_is_no_record_is_not_one(label: str | None) -> None:
    extra = [label, None, None, 1500, 150, 7959, 0.15, 7.96]
    rows = months()
    line = read(Gas=[*rows[:-1], extra, rows[-1]]).line("gas")
    assert records(line) == [1000.0, 2000.0] and line.found["activity.total"].value == 3000.0


@pytest.mark.parametrize("years", [(2023, 2024, 2025), ("2023", "FY2024", "2025")])
def test_a_row_of_another_year_is_not_this_years(years: tuple[Any, ...]) -> None:
    rows = [["Year", "Therms", "CO2 (kg)"], *([y, 900 + n, 4775 + n] for n, y in enumerate(years))]
    line = read(Gas=[["Natural gas, North Plant"], [], *rows]).line("gas")
    assert records(line) == [] and line.found["activity.total"].value == 902.0


def test_two_tables_of_records_for_one_line_are_not_put_together() -> None:
    for line in (read(Gas=months(), Copy=months()).line("gas"), read(Gas=[*months(), [], [], *months()]).line("gas")):
        assert records(line) == [] and "activity.total" in line.ambiguous


def test_a_summary_that_says_otherwise_leaves_the_line_unsaid() -> None:
    summary = [["Summary"], [], ["Source", "CO2 (t)", "CO2e (t)"], ["Natural gas, North Plant", 16.5, 16.6]]
    line = read(Gas_North=months(), Factors=FACTORS, Summary=summary).line("gas")
    assert "mass.CO2" not in line.found and "activity.total" in line.ambiguous


def test_a_factor_that_does_not_give_the_mass_is_not_the_lines() -> None:
    other = [*FACTORS[:3], ["Natural gas", "MMBtu", 53.2, "kg CO2 per MMBtu", 1, "g CH4 per MMBtu"], *FACTORS[4:]]
    found = values(read(Gas_North=months(), Factors=other).line("gas"))
    assert "ef.CO2" not in found and "ef.CH4" in found


@pytest.mark.parametrize("title", ["Natural gas and diesel, North Plant", "Natural gas, North Plant and South Plant",
                                   "Natural gas", "North Plant"])
def test_a_title_that_names_no_one_line_is_not_read(title: str) -> None:
    rows = months()
    rows[0] = [title]
    assert read(Tab=rows, Factors=FACTORS).line("gas").found == {}


def test_a_long_tab_name_or_title_and_a_tab_of_another_year_read_nothing() -> None:
    rows = months()
    rows[0] = ["Natural gas, North Plant " + "x" * 400]
    assert read(Tab=rows).line("gas").found == {}
    assert read(Gas_2023=[["Natural gas, North Plant"], *months()[1:]]).line("gas").found == {}


def test_sustentras_ai_cannot_take_a_vehicle_row_and_an_older_answer_from_one_is_dropped() -> None:
    grid = grid_of({"Fleet": fleet()})
    located = rules.locate(grid, LINES)
    asked = ai.wanted(located, LINES)
    answer = ai._Answer(line="diesel", value_id="activity.total", sheet="Fleet", cell="B5", value="700")
    assert ai.check(grid, answer, {ln.key: ln for ln in LINES}, asked, located) == "vehicles"

    def item(sheet: str, cell: str) -> dict[str, Any]:
        return {"origin": "ai", "value": 1, "source": {"sheet": sheet, "cell": cell}}

    kept = column.with_ai_answers({"found": {}, "not_found": ["activity.total", "share"], "ambiguous": {}},
                                  {"found": {"activity.total": item("Fleet", "B5"), "share": item("Shares", "B5")}},
                                  partial(located.refuses, "diesel"))
    assert set(kept["found"]) == {"share"} and kept["not_found"] == ["activity.total"]
