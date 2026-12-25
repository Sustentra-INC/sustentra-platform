"""The rules that locate company values (BE-11c/BE-11m), on Claire's two fictional sample workbooks ("Example
Construction": Sample A, a typical layout; Sample B, a messy one) and on small invented grids. Expected cells and values
are hand-worked from Claire's sample workbooks, read cell by cell; the answer key itself is never in the repository."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services import methodology_issues as issues
from backend.app.services.company_column import grid as grids
from backend.app.services.company_column import rules
from backend.app.services.company_column.values import Located

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "company_workbooks"
SAMPLE_A = FIXTURES / "sample_a_typical.xlsx"
SAMPLE_B = FIXTURES / "sample_b_messy.xlsx"
IRV_GAS, IRV_DIESEL = "s1:stationary:natural-gas:irv", "s1:stationary:distillate-fuel-oil-no-2:irv"
GVL_GAS, GVL_DIESEL, GVL_PROPANE = ("s1:stationary:natural-gas:gvl", "s1:stationary:distillate-fuel-oil-no-2:gvl",
                                   "s1:stationary:propane:gvl")


def setup_lines() -> list[rules.LineRef]:
    setup = json.loads((FIXTURES / "example_construction_setup.json").read_text())
    names = {f["facilityId"]: f["name"] for f in setup["facilities"]}
    return [rules.LineRef(ln["key"], ln["facility"], (ln["facility"], names[ln["facility"]]), ln["fuel"], ln["unit"])
            for ln in setup["lines"]]


@lru_cache(maxsize=2)
def located(path: Path) -> Located:
    output = ExcelParser().parse(str(path), "DOC-A", "RUN-1")
    return rules.locate(grids.from_parser_output(output), setup_lines())


def cell_of(result: Located, key: str, value_id: str) -> tuple[str, str]:
    found = result.line(key).found[value_id]
    return found.sheet, found.cell


# --- Sample A: one row per quarterly record, one row per line in an annual table ------------------------------------
def test_sample_a_line_totals_come_from_the_annual_table_row_of_the_line() -> None:
    a = located(SAMPLE_A)
    gas = a.line(IRV_GAS).found
    assert cell_of(a, IRV_GAS, "activity.total") == ("Stationary Combustion", "G25")
    assert gas["activity.total"].value == pytest.approx(33599.33, rel=1e-12) and gas["activity.total"].unit == "therm"
    assert cell_of(a, IRV_GAS, "mass.CO2") == ("Stationary Combustion", "I25")
    assert gas["mass.CO2"].value == pytest.approx(178.278045, rel=1e-12)
    assert cell_of(a, IRV_GAS, "total") == ("Stationary Combustion", "Q25")
    assert [p[2] for p in gas["identity"].parts] == ["C25", "E25", "A25"]  # facility, fuel, scope


def test_sample_a_records_are_the_quarterly_rows_and_add_up_to_the_total() -> None:
    gas = located(SAMPLE_A).line(IRV_GAS).found
    records = [gas[f"activity.record.{n}"] for n in (1, 2, 3, 4)]
    assert [r.cell for r in records] == ["G4", "G5", "G6", "G7"]
    # 15,199.58 + 4,350.03 + 2,849.66 + 11,200.06 = 33,599.33 therms (Claire's sample)
    assert sum(float(r.value) for r in records) == pytest.approx(33599.33, rel=1e-12)
    assert "activity.record.5" not in gas


def test_sample_a_heat_content_of_a_therm_is_the_unit_conversion_not_an_hhv() -> None:
    a = located(SAMPLE_A)
    gas = a.line(IRV_GAS).found
    assert gas["unit_conversion"].value == 0.1 and gas["unit_conversion"].unit == "MMBtu/therm"
    assert gas["unit_conversion"].cell == "I4" and ("Stationary Combustion", "I7") in gas["unit_conversion"].also_in
    assert not any(k.startswith("hhv.") for k in gas)
    diesel = a.line(IRV_DIESEL).found  # supplier tickets: 0.1374 and 0.1371 MMBtu per gallon
    assert (diesel["hhv.1"].cell, diesel["hhv.1"].value, diesel["hhv.1"].unit) == ("I8", 0.1374, "MMBtu/gal")
    assert (diesel["hhv.2"].cell, diesel["hhv.2"].value) == ("I9", 0.1371)
    assert "unit_conversion" not in diesel
    fire_pump = a.line(GVL_DIESEL).found  # no heat content: the company used Eq. 1
    assert not any(k.startswith("hhv.") for k in fire_pump) and "unit_conversion" not in fire_pump


def test_sample_a_factors_link_the_factor_table_row_the_calculation_copied_them_from() -> None:
    a = located(SAMPLE_A)
    co2 = a.line(IRV_GAS).found["ef.CO2"]
    assert (co2.sheet, co2.cell, co2.value, co2.unit) == ("Emission Factors", "D5", 53.06, "kg/MMBtu")
    assert ("Stationary Combustion", "M4") in co2.also_in
    # the fire pump's diesel is per gallon (row 7), the generator's per MMBtu (row 6); the mobile diesel factor
    # (10.21 on row 13) has no CH4 and N2O on its row, so the stationary row wins
    assert cell_of(a, GVL_DIESEL, "ef.CO2") == ("Emission Factors", "D7")
    assert a.line(GVL_DIESEL).found["ef.CH4"].unit == "g/gal"
    assert cell_of(a, IRV_DIESEL, "ef.N2O") == ("Emission Factors", "F6")


def test_sample_a_share_is_read_as_a_fraction_and_the_jv_line_total_is_after_the_share() -> None:
    gvl = located(SAMPLE_A).line(GVL_GAS).found
    assert (gvl["share"].cell, gvl["share"].value, gvl["share"].unit) == ("M29", 0.6, "fraction")
    # 286.034642 mtCO2e at 100%, 60% held: 171.6207852 (Claire's sample)
    assert gvl["sum_co2e"].value == pytest.approx(286.034642, rel=1e-12)
    assert gvl["total"].value == pytest.approx(171.6207852, rel=1e-12)


def test_sample_a_has_no_co2e_per_gas_so_none_is_found() -> None:
    gas = located(SAMPLE_A).line(IRV_GAS).found
    assert not any(k.startswith("co2e.") for k in gas)


def test_sample_a_engagement_values() -> None:
    eng = located(SAMPLE_A).engagement.found
    assert {g: (eng[f"gwp.{g}"].cell, eng[f"gwp.{g}"].value) for g in ("CO2", "CH4", "N2O")} == {
        "CO2": ("B46", 1.0), "CH4": ("B47", 30.0), "N2O": ("B48", 273.0)}
    assert (eng["ef_source"].sheet, eng["ef_source"].cell) == ("Emission Factors", "H5")
    assert (eng["category.stationary.co2e"].sheet, eng["category.stationary.co2e"].cell) == ("Summary", "I12")
    assert eng["category.stationary.co2e"].value == pytest.approx(670.2273511159, rel=1e-12)
    assert (eng["scope1.co2e"].cell, eng["category.stationary.CO2"].cell) == ("I16", "B12")


# --- Sample B: lines are columns under merged headers, records on monthly tabs --------------------------------------
def test_sample_b_lines_are_columns_and_a_merged_site_header_covers_its_columns() -> None:
    b = located(SAMPLE_B)
    assert [p[2] for p in b.line(IRV_DIESEL).found["identity"].parts] == ["C3", "D4", "D5"]  # C3:D3 merged
    assert [p[2] for p in b.line(GVL_PROPANE).found["identity"].parts] == ["G3", "I4", "I5"]  # G3:I3 merged
    assert cell_of(b, IRV_DIESEL, "activity.total") == ("S1 Calc", "D6")
    assert cell_of(b, GVL_GAS, "co2e.CH4") == ("S1 Calc", "G20")  # section "CO2e by gas, 100%"
    assert cell_of(b, GVL_GAS, "mass.CH4") == ("S1 Calc", "G16")  # section "Emissions, 100%"
    assert cell_of(b, GVL_GAS, "total") == ("S1 Calc", "G28")  # section "Equity share", CO2e
    assert cell_of(b, GVL_GAS, "share") == ("S1 Calc", "G24")


def test_sample_b_records_come_from_the_monthly_tabs_and_take_the_line_unit() -> None:
    b = located(SAMPLE_B)
    records = sorted((v for k, v in b.line(IRV_GAS).found.items() if k.startswith("activity.record.")),
                     key=lambda f: int(f.value_id.rsplit(".", 1)[1]))
    assert [r.sheet for r in records][:3] == ["Jan-24", "Feb-24", "Mar-24"] and len(records) == 12
    assert {r.cell for r in records} == {"D5"} and {r.unit for r in records} == {"therm"}
    diesel = b.line(IRV_DIESEL).found
    assert [(diesel[k].sheet, diesel[k].cell) for k in ("activity.record.1", "activity.record.2")] == [
        ("Mar-24", "D9"), ("Sep-24", "D9")]
    # the tickets' heat content is printed in Btu per gallon: kept as printed, with no unit
    assert (diesel["hhv.1"].sheet, diesel["hhv.1"].value, diesel["hhv.1"].unit) == ("Mar-24", 137400.0, None)


def test_sample_b_conversion_row_holds_a_therm_conversion_and_a_propane_heat_content() -> None:
    b = located(SAMPLE_B)
    assert cell_of(b, IRV_GAS, "unit_conversion") == ("S1 Calc", "C8")
    propane = b.line(GVL_PROPANE).found
    assert (propane["hhv.1"].cell, propane["hhv.1"].value, propane["hhv.1"].unit) == ("I8", 0.091, "MMBtu/gal")
    assert "unit_conversion" not in propane


def test_sample_b_factors_trace_to_ef_2024_and_engagement_values_are_found() -> None:
    b = located(SAMPLE_B)
    assert cell_of(b, IRV_GAS, "ef.CO2") == ("EF_2024", "D5")
    assert cell_of(b, GVL_DIESEL, "ef.CO2") == ("EF_2024", "D7")
    eng = b.engagement.found
    assert (eng["gwp.CH4"].sheet, eng["gwp.CH4"].cell) == ("EF_2024", "B14")
    assert (eng["ef_source"].sheet, eng["ef_source"].cell) == ("EF_2024", "A10")
    assert (eng["category.stationary.co2e"].sheet, eng["category.stationary.co2e"].cell) == ("Inventory 2024", "F6")
    assert eng["scope1.co2e"].cell == "F10"


# --- small invented grids ---------------------------------------------------------------------------------------
def grid_of(rows: dict[str, list[list[object]]]) -> grids.Grid:
    grid = grids.Grid()
    for sheet, table in rows.items():
        for r, row in enumerate(table, start=1):
            for c, value in enumerate(row, start=1):
                if value is not None and str(value).strip():
                    grid.add(sheet, r, c, str(value))
    return grid


LINES = [rules.LineRef("s1:stationary:natural-gas:plant-1", "P1", ("P1", "North Plant"), "Natural Gas", "therm"),
         rules.LineRef("s1:stationary:natural-gas:plant-2", "P2", ("P2", "South Plant"), "Natural Gas", "therm")]


def test_two_rows_that_both_fit_one_line_with_different_numbers_are_never_added_or_chosen() -> None:
    grid = grid_of({"Calc": [["Site", "Fuel", "Use", "Annual quantity", "CO2 (mt)"],
                             ["P1", "Natural gas", "Boiler", 100, 5.3],
                             ["P1", "Natural gas", "Kitchen", 40, 2.1],
                             ["P2", "Natural gas", "Boiler", 70, 3.7]]})
    result = rules.locate(grid, LINES)
    p1 = result.line(LINES[0].key)
    # two rows for one line make the table a records table: each row is a record, no total is invented
    assert "activity.total" not in p1.found
    assert [p1.found[f"activity.record.{n}"].value for n in (1, 2)] == [100.0, 40.0]


def test_a_line_in_two_totals_tables_is_ambiguous_even_when_they_agree() -> None:
    grid = grid_of({"Summary": [["Site", "Fuel", "Annual quantity"], ["P1", "Natural gas", 100],
                                ["P2", "Natural gas", 70]],
                    "Detail": [["Site", "Fuel", "Annual quantity"], ["North Plant", "Nat gas", 101],
                               ["South Plant", "Nat gas", 70]]})
    result = rules.locate(grid, LINES)
    for line in LINES:  # which table is this year's is not said: nothing is suggested
        assert "activity.total" not in result.line(line.key).found and "identity" not in result.line(line.key).found
    ambiguous = result.line(LINES[0].key).ambiguous
    assert ambiguous["activity.total"] == [("Summary", "C2"), ("Detail", "C2")]  # listed by value id, with its cells
    assert set(ambiguous) == {"activity.total"}


def test_two_totals_tables_list_each_ambiguous_value_by_its_id_and_no_unit_or_period() -> None:
    grid = grid_of({"Summary": [["Site", "Fuel", "Annual quantity", "Unit", "CO2e (t)"],
                                ["P1", "Natural gas", 100, "therms", 5.3]],
                    "Detail": [["Site", "Fuel", "Consumption", "Unit", "Total (tCO2e)", "CO2 (t)"],
                               ["P1", "Nat gas", 100, "therms", 5.3, 5.29]]})
    result = rules.locate(grid, LINES)
    line = result.line(LINES[0].key)
    assert line.found == {}
    assert line.ambiguous == {"activity.total": [("Summary", "C2"), ("Detail", "C2")],
                              "sum_co2e": [("Summary", "E2")], "total": [("Detail", "E2")],
                              "mass.CO2": [("Detail", "F2")]}


def test_a_facility_named_only_inside_a_utility_name_is_not_a_fuel_cell() -> None:
    grid = grid_of({"Sites": [["Site", "Gas utility", "Equity share (%)"], ["P1", "Northern Natural Gas Co", 0.5]]})
    assert rules.locate(grid, LINES).line(LINES[0].key).found == {}


def test_header_words_name_the_values() -> None:
    assert rules.classify("CO2 factor (kg per Factor basis unit)") == rules.Kind("ef", "CO2", numerator="kg",
                                                                                  per="factor")
    assert rules.classify("CO2e (mt, equity share)") == rules.Kind("total", unit="t")
    assert rules.classify("CH4 (mt, equity share)") == rules.Kind("mass_share", "CH4", unit="t")
    assert rules.classify("CO2e by gas, 100% | N2O | t CO2e") == rules.Kind("co2e", "N2O", unit="t")
    assert rules.classify("Equity share | Ownership | %") == rules.Kind("share")
    assert rules.classify("Heat content source (added for visibility)") is None
    assert rules.classify("Quarter") == rules.Kind("period")
    # the reviewer's traps: no unit is assumed, a bare % is not a share, money is not activity
    assert rules.classify("CO2 (kg)") == rules.Kind("mass", "CO2", unit="kg")
    assert rules.classify("Emissions | CO2") == rules.Kind("mass", "CO2", unit=None)
    assert rules.classify("Total (tCO2e)") == rules.Kind("co2e_total", unit="t")
    assert rules.classify("CO2 equivalent (t)") == rules.Kind("co2e_plain", unit="t")
    assert rules.classify("CO2-eq (short tons)") == rules.Kind("co2e_plain", unit=None)
    assert rules.classify("Reported CO2e (t)") == rules.Kind("total", unit="t")
    for header in ("Change vs prior year (%)", "% change", "Biogenic %", "Spend amount (USD)", "t", "kg", "tonnes"):
        assert rules.classify(header) is None, header
    assert rules.classify("Jan") == rules.Kind("month") and rules.classify("Annual total") == rules.Kind("annual")


def test_prior_year_comparison_budget_and_other_year_sheets_are_not_read_for_lines() -> None:
    grid = grid_of({"GHG Data": [["FY2024 fuel inventory"], ["Site", "Fuel", "Qty", "Unit"],
                                 ["P1", "Natural gas", 100, "therms"]],
                    "FY2023 comparison": [["Site", "Fuel", "Consumption", "Unit"], ["P1", "Natural gas", 90, "therms"]],
                    "Budget": [["Site", "Fuel", "Consumption", "Unit"], ["P2", "Natural gas", 80, "therms"]],
                    "2022": [["Site", "Fuel", "Consumption", "Unit"], ["P2", "Natural gas", 75, "therms"]]})
    assert rules.skipped_sheets(grid) == {"FY2023 comparison", "Budget", "2022"}
    result = rules.locate(grid, LINES)
    assert result.line(LINES[0].key).found["activity.total"].value == 100.0
    assert result.line(LINES[1].key).found == {}
    assert rules.skipped_sheets(grid, 2022) == {"GHG Data", "FY2023 comparison", "Budget"}


@pytest.mark.parametrize("header, unit, assumed", [
    ("CO2 emission factor (lb/MMBtu)", "lb/MMBtu", False),
    ("CO2 emission factor (per MMBtu)", "kg/MMBtu", True),  # no mass printed: kg is taken, and marked
    ("CO2 emission factor (kg per ton)", "kg/short_ton", True),  # short or metric: not printed
])
def test_a_factor_whose_unit_is_partly_taken_is_marked_and_not_compared(header: str, unit: str, assumed: bool) -> None:
    grid = grid_of({"Calc": [["Facility", "Fuel", "Therms", header], ["IRV", "Natural gas", 100, 116.98]]})
    line = rules.LineRef(IRV_GAS, "IRV", ("IRV",), "Natural Gas", "therm")
    result = rules.locate(grid, [line])
    found = result.line(IRV_GAS).found["ef.CO2"]
    assert (found.unit, found.unit_assumed) == (unit, assumed)
    stored = found.suggestion("D", None, "now")
    assert stored.get("unit_assumed", False) is assumed
    states = {IRV_GAS: {"located": {"found": {"ef.CO2": stored}}, "decisions": {}}}
    assert bool(issues.workbook_facts(states)["factors"]) is not assumed
    record = {"suggestion": {"value": {"database": "EPA Hub 2025"}}}
    if header.endswith("(per MMBtu)"):  # 116.98 lb/MMBtu read as kg would be a false Mismatch
        assert issues.issues_of("factor:scope1:x", record, issues.workbook_facts(states)) == []


def test_a_per_unit_factor_on_a_tons_line_is_marked_assumed() -> None:
    # "per unit" takes the line's unit; "tons" doesn't say short or metric, so the unit is not compared
    grid = grid_of({"Calc": [["Facility", "Fuel", "Quantity", "Unit", "CO2 emission factor (kg per unit)"],
                              ["IRV", "Coal", 10, "tons", 2100.0]]})
    line = rules.LineRef(IRV_GAS, "IRV", ("IRV",), "Coal", "tons")
    found = rules.locate(grid, [line]).line(IRV_GAS).found.get("ef.CO2")
    assert found is not None
    assert found.unit is None or found.unit_assumed, found  # never compared as a known ton
