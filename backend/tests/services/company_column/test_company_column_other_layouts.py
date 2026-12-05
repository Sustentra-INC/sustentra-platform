"""Layouts unlike Claire's samples (invented workbooks, built here): the locator must never suggest a wrong value or a
wrong unit; leaving a value out is better. Hand-written expectations, cell by cell."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.company_column import grid as grids
from backend.app.services.company_column import rules
from backend.app.services.company_column.values import Located


def run(path: Path, lines: list[rules.LineRef]) -> Located:
    return rules.locate(grids.from_parser_output(ExcelParser().parse(str(path), "DOC", "RUN")), lines)


def line(key: str, facility: str, name: str, fuel: str) -> rules.LineRef:
    return rules.LineRef(key, facility, (facility, name), fuel, None)


def cells(result: Located, key: str) -> dict[str, tuple[str, str, object, str | None]]:
    return {k: (f.sheet, f.cell, f.value, f.unit) for k, f in result.line(key).found.items()}


GAS_A, OIL_A, GAS_B = "s1:stationary:natural-gas:a", "s1:stationary:distillate-fuel-oil-no-2:a", \
    "s1:stationary:natural-gas:b"
FLAT_LINES = [line(GAS_A, "A", "Alder Works", "Natural Gas"), line(OIL_A, "A", "Alder Works", "Distillate Fuel Oil No. 2"),
              line(GAS_B, "B", "Birch Depot", "Natural Gas")]


def flat(path: Path) -> Path:
    """One flat table: masses in kg, a total in tCO2e, ownership as a fraction, spend in USD, a factor table and a GWP
    table below, and last year's figures on a comparison sheet."""

    book = Workbook()
    sheet = book.active
    sheet.title = "Fuel data"
    sheet["A1"] = "FY2024 combustion inventory"
    sheet.append([])
    sheet.append(["Facility", "Fuel", "Qty", "Unit", "Spend amount (USD)", "EF (kg CO2/unit)", "CO2 (kg)",
                  "CH4 (kg)", "Total (tCO2e)", "Ownership %", "Change vs prior year (%)"])
    sheet.append(["Alder Works", "Natural gas", 1000, "therms", 1250.5, 5.3, 5300, 0.5, 5.314, 1.0, 4.5])
    sheet.append(["Alder Works", "Diesel", 200, "gallons", 800.0, 10.21, 2042, 0.08, 2.05, 1.0, -2.0])
    sheet.append(["Birch Depot", "Natural gas", 400, "therms", 520.0, 5.3, 2120, 0.2, 1.063, 0.5, 12.0])
    sheet.append([])
    sheet.append(["Emission factors"])
    sheet.append(["Fuel", "Unit", "kg CO2 per unit"])
    sheet.append(["Natural gas", "therm", 5.3])
    sheet.append(["Diesel", "gallon", 10.21])
    comparison = book.create_sheet("FY2023 comparison")
    comparison.append(["Facility", "Fuel", "Consumption", "Unit", "CO2e (t)"])
    comparison.append(["Alder Works", "Natural gas", 1100, "therms", 5.9])
    book.save(path)
    return path


def test_flat_table_masses_stay_in_kg_and_last_years_sheet_is_not_read(tmp_path: Path) -> None:
    result = run(flat(tmp_path / "flat.xlsx"), FLAT_LINES)
    gas = cells(result, GAS_A)
    assert gas["activity.total"] == ("Fuel data", "C4", 1000.0, "therm")  # not the spend, not FY2023
    assert gas["mass.CO2"] == ("Fuel data", "G4", 5300.0, "kg") and gas["mass.CH4"][3] == "kg"
    assert gas["total"] == ("Fuel data", "I4", 5.314, "t CO2e")
    assert "sum_co2e" not in gas  # last year's CO2e (t) is never this year's
    assert gas["share"] == ("Fuel data", "J4", 1.0, "fraction")
    assert gas["ef.CO2"] == ("Fuel data", "C10", 5.3, "kg/therm")
    assert gas["identity"][2] == "Alder Works"
    birch = cells(result, GAS_B)
    assert birch["share"] == ("Fuel data", "J6", 0.5, "fraction")  # "Change vs prior year (%)" is not a share


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def months_as_columns(path: Path) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Monthly fuel"
    sheet.append([])
    sheet.append(["Site", "Fuel type", "Units", *MONTHS, "Annual total", "Heat content (MMBtu/unit)",
                  "CO2 (t)", "CO2e (t)", "Change vs prior year (%)"])
    gas = [100 + i for i in range(12)]
    oil = [10 + i for i in range(12)]
    sheet.append(["Alder Works", "Natural Gas", "therms", *gas, sum(gas), 0.1, 6.0, 6.1, -3.5])
    sheet.append(["Alder Works", "No. 2 fuel oil", "gal", *oil, sum(oil), 0.138, 1.9, 1.95, 0.04])
    book.save(path)
    return path


def test_months_as_columns_are_records_and_the_annual_column_is_the_total(tmp_path: Path) -> None:
    result = run(months_as_columns(tmp_path / "months.xlsx"), FLAT_LINES[:2])
    gas = cells(result, GAS_A)
    assert [gas[f"activity.record.{n}"][1] for n in range(1, 13)] == [f"{c}3" for c in "DEFGHIJKLMNO"]
    assert gas["activity.record.1"][3] == "therm"
    # 100 + 101 + ... + 111 = 1,266 therms
    assert gas["activity.total"] == ("Monthly fuel", "P3", 1266.0, "therm")
    assert gas["unit_conversion"] == ("Monthly fuel", "Q3", 0.1, "MMBtu/therm")
    assert gas["sum_co2e"] == ("Monthly fuel", "S3", 6.1, "t CO2e") and "total" not in gas
    assert "share" not in gas  # a % change is never a share, even near 0 to 1
    assert cells(result, OIL_A)["hhv.1"] == ("Monthly fuel", "Q4", 0.138, "MMBtu/gal")
    assert "share" not in cells(result, OIL_A)


def facility_columns(path: Path) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Calc"
    sheet["B3"], sheet["D3"] = "Alder Works", "Birch Depot"
    sheet.merge_cells("B3:C3")
    sheet["B4"], sheet["C4"], sheet["D4"] = "Natural gas", "Diesel", "Natural gas"
    for row, label, values in [(6, "Consumption", [800, 150, 300]), (7, "Unit", ["therm", "gal", "therm"]),
                               (9, "Emissions (metric tons)", None), (10, "CO2", [4.2, 1.5, 1.6]),
                               (12, "Total CO2e (t)", [4.25, 1.52, 1.61]), (13, "Equity share", [0.75, 0.75, 1.0]),
                               (14, "Reported CO2e (t)", [3.1875, 1.14, 1.61])]:
        sheet.cell(row, 1, label)
        for column, value in enumerate(values or [], start=2):
            sheet.cell(row, column, value)
    book.save(path)
    return path


def test_reported_co2e_is_the_total_after_the_share_and_metric_tons_are_t(tmp_path: Path) -> None:
    result = run(facility_columns(tmp_path / "columns.xlsx"), FLAT_LINES)
    oil = cells(result, OIL_A)
    assert oil["identity"][:2] == ("Calc", "B3")  # the merged header covers the diesel column
    assert oil["mass.CO2"] == ("Calc", "C10", 1.5, "t")
    assert oil["sum_co2e"] == ("Calc", "C12", 1.52, "t CO2e") and oil["total"] == ("Calc", "C14", 1.14, "t CO2e")
    assert oil["share"] == ("Calc", "C13", 0.75, "fraction")


def two_row_header(path: Path) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Inventory"
    sheet.append([])
    sheet.append(["Location", "Energy source", "Activity", "Emissions", None, "Emissions"])
    sheet.append([None, None, "(units)", "CO2", "CH4", "kg CO2e"])
    sheet.append(["Alder Works", "Natural gas", 5000, 26.5, 0.0025, 26584.25])
    sheet.append([])
    sheet.append(["Scope 1 total", None, None, None, None, 26584.25])
    book.save(path)
    return path


def test_a_two_row_header_with_no_mass_unit_suggests_no_mass_and_kg_co2e_stays_kg(tmp_path: Path) -> None:
    result = run(two_row_header(tmp_path / "two_rows.xlsx"), FLAT_LINES[:1])
    gas = cells(result, GAS_A)
    assert not any(k.startswith("mass.") for k in gas)  # "Emissions / CO2": t or kg is not said
    assert gas["sum_co2e"] == ("Inventory", "F4", 26584.25, "kg CO2e")
    assert gas["activity.total"] == ("Inventory", "C4", 5000.0, None)  # no unit printed: none given
    scope = result.engagement.found["scope1.co2e"]
    assert (scope.cell, scope.unit) == ("F6", "kg CO2e")


@pytest.mark.parametrize("header", ["Emissions (tons)", "CO2", "CO2 emissions"])
def test_a_mass_with_no_or_an_ambiguous_unit_is_left_out(tmp_path: Path, header: str) -> None:
    book = Workbook()
    sheet = book.active
    sheet.append(["Facility", "Fuel", "Qty", "Unit", header])
    sheet.append(["Alder Works", "Natural gas", 1000, "therms", 5.3])
    book.save(tmp_path / "x.xlsx")
    assert not any(k.startswith("mass.") for k in run(tmp_path / "x.xlsx", FLAT_LINES[:1]).line(GAS_A).found)
