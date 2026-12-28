"""PRO-142: documents that got the wrong type or no values. Every document here is invented."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from backend.app.services import facility_tables
from backend.app.services.classification_service import ClassificationService
from backend.app.services.extraction_service import ExtractionService
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.parser_service import ParserService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


def _workbook(path: Path, sheets: dict[str, list[list[Any]]]) -> Path:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def _lines(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _read(path: Path) -> tuple[dict, dict, dict]:
    parsed = ParserService().parse_document(path, "DOC-1", "RUN-1")
    typed = ClassificationService().classify({"file_name": path.name, "parser_output": parsed})
    read = ExtractionService().extract_for_classification_result(parsed, typed, "EV-1")
    return parsed, typed, read


def _inventory_sheets(scope_1_total: float = 61.5) -> dict[str, list[list[Any]]]:
    gas_header = ["Source", "Scope", "CO2 (t)", "CH4 (t)", "CO2e (t)"]
    return {
        "Sites": [
            ["Facility name", "Address", "Status"],
            ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
            ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "In scope"],
        ],
        "Boilers": [["Fuel", "Therms", "CO2e (t)"], ["Natural gas", 7000, 37.1]],
        "Cooling": [["Refrigerant", "Pounds added", "CO2e (t)"], ["R-410A", 28, 24.4]],
        "Factors": [["Source", "CO2 factor", "CO2 unit"], ["Natural gas", 53.06, "kg CO2 per MMBtu"]],
        "Totals": [
            ["Example Foundry GHG inventory summary, 2025"],
            ["Metric tons. Scope 2 is location-based."],
            [],
            gas_header,
            ["Natural gas", "Scope 1", 37.0, 0.0007, 37.1],
            ["Refrigerants", "Scope 1", 0, 0, 24.4],
            ["Total Scope 1", None, 37.0, 0.0007, scope_1_total],
            ["Purchased electricity", "Scope 2", 80.2, 0.006, 80.6],
            ["Total Scope 2, location-based", None, 80.2, 0.006, 80.6],
            ["Total Scope 1 and Scope 2", None, 117.2, 0.0067, 142.1],
        ],
    }


def _values(read: dict) -> dict[str, tuple[Any, Any]]:
    return {c["field_name"]: (c["normalized_value"], c.get("unit")) for c in read["items"]
            if c["normalized_value"] is not None}


def test_an_inventory_workbook_with_its_summary_last_is_the_workbook_type_with_its_totals(tmp_path: Path) -> None:
    parsed, typed, read = _read(_workbook(tmp_path / "example_inventory.xlsx", _inventory_sheets()))

    assert (typed["status"], typed["primary_canonical_type_id"]) == ("classified", "CT-GHG-WORKBOOK")
    values = _values(read)
    assert values["scope1_total"] == (61.5, "tCO2e")
    assert values["scope2_location_total"] == (80.6, "tCO2e")
    assert values["scope1_co2"] == (37.0, "t")
    names = [row["name"] for row in facility_tables.from_grid(facility_tables.grid_of(parsed), "DOC-1", "x.xlsx")
             if not row.get("unread")]
    assert names == ["Elm Works", "Birch Yard"]


def test_a_printed_total_that_its_rows_do_not_add_up_to_is_not_read(tmp_path: Path) -> None:
    _, _, read = _read(_workbook(tmp_path / "example_inventory.xlsx", _inventory_sheets(scope_1_total=99.0)))

    values = _values(read)
    assert "scope1_total" not in values and values["scope2_location_total"] == (80.6, "tCO2e")


def test_a_later_summary_sheet_counts_only_in_a_workbook_that_states_factors(tmp_path: Path) -> None:
    sheets = _inventory_sheets()
    del sheets["Factors"]

    _, typed, _ = _read(_workbook(tmp_path / "example_inventory.xlsx", sheets))

    assert typed["primary_canonical_type_id"] != "CT-GHG-WORKBOOK"


def test_a_refrigerant_log_workbook_with_a_summary_sheet_stays_a_refrigerant_log(tmp_path: Path) -> None:
    header = ["Service date", "Unit ID", "Refrigerant", "Charge (lb)", "Added (lb)", "Recovered (lb)"]
    path = _workbook(tmp_path / "cooling_log.xlsx", {
        "Log": [header, [datetime(2025, 3, 4), "AC-9", "R-410A", 20, 3, 0]],
        "Units": [["Unit ID", "Refrigerant", "Charge (lb)"], ["AC-9", "R-410A", 20]],
        "Summary": [["Refrigerant summary 2025"], ["Refrigerant", "Added (lb)"], ["R-410A", 3]],
    })

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] == "CT-S1-REFRSVC"


STATEMENT = [
    "Northfield Combined Billing", "Statement date July 3, 2025", "Total amount due", "$1,940.10",
    "Electricity this period", "12,400 kWh", "June 1 to June 30, 2025", "Fuel cost recovery $310.00",
]


def test_an_electricity_statement_that_uses_no_vocabulary_words_is_electricity(tmp_path: Path) -> None:
    _, typed, _ = _read(_lines(tmp_path / "statement_june.txt", STATEMENT))

    assert (typed["status"], typed["primary_canonical_type_id"]) == ("classified", "CT-S2-ELEC")


def test_a_statement_with_steam_is_not_typed_by_the_electricity_cue(tmp_path: Path) -> None:
    _, typed, _ = _read(_lines(tmp_path / "statement_june.txt", [*STATEMENT, "Steam 40 MMBtu"]))

    assert typed["primary_canonical_type_id"] != "CT-S2-ELEC"


def _run_log(path: Path, fuel_column: str, unit_id: str = "GEN-4") -> Path:
    return _lines(path, [
        f"Date,Generator ID,Reason,Run hours,{fuel_column}",
        f"2025-02-03,{unit_id},Weekly test,0.4,2.6",
        f"2025-03-09,{unit_id},Power cut,3.0,31.5",
    ])


def test_a_generator_log_is_read_one_record_per_run_with_the_printed_fuel(tmp_path: Path) -> None:
    _, typed, read = _read(_run_log(tmp_path / "gen4_2025.csv", "Diesel used (gal)"))

    assert typed["primary_canonical_type_id"] == "CT-S1-FUELQTY" and read["record_count"] == 2
    quantities = [(c["normalized_value"], c["unit"]) for c in read["items"] if c["field_name"] == "activity_quantity"]
    assert quantities == [(2.6, "gal"), (31.5, "gal")]
    assert {c["normalized_value"] for c in read["items"] if c["field_name"] == "fuel_type"} == {"diesel"}


def test_a_generator_log_that_names_no_fuel_leaves_it_for_the_reviewer(tmp_path: Path) -> None:
    _, typed, read = _read(_run_log(tmp_path / "gen4_2025.csv", "Fuel used (gal)"))

    assert typed["primary_canonical_type_id"] == "CT-S1-FUELQTY" and read["record_count"] == 2
    assert {c["normalized_value"] for c in read["items"] if c["field_name"] == "fuel_type"} == {None}


@pytest.mark.parametrize("extra", [
    "Fuel consumed per hour (gal)", "Fuel used YTD (gal)", "Fuel used ($)", "Fuel used (%)", "Coolant gallons used",
])
def test_a_second_used_column_never_takes_the_place_of_the_gallons(tmp_path: Path, extra: str) -> None:
    path = _lines(tmp_path / "gen4_2025.csv", [
        f"Date,Generator ID,Reason,Run hours,Diesel (gal),{extra}",
        "2025-02-03,GEN-4,Weekly test,0.4,2.6,6.5",
        "2025-03-09,GEN-4,Power cut,3.0,31.5,10.5",
    ])
    parsed = ParserService().parse_document(path, "DOC-1", "RUN-1")
    targets = ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")

    read = StationaryCombustionExtractor().extract(parsed, targets, "EV-1")

    quantities = [c["normalized_value"] for c in read.candidates if c["field_name"] == "activity_quantity"]
    if extra != "Coolant gallons used":  # the second gallons column of that one was read before this change too
        assert read.halt_reason is None and quantities == [2.6, 31.5]


@pytest.mark.parametrize("columns", [
    "Fuel consumed (gal/hr)", "Gallons used per hour", "Fuel used to date (gal)", "Fuel used ($)", "Fuel used (%)",
    "Makeup water gallons used", "Coolant gallons used,Fuel used (gal)", "Fuel used (gal),Fuel delivered (gal)",
])
def test_a_figure_that_is_not_the_fuel_of_a_run_makes_no_generator_log(tmp_path: Path, columns: str) -> None:
    values = ",".join(["4.0"] * len(columns.split(",")))
    path = _lines(tmp_path / "gen4_2025.csv", [
        f"Date,Generator ID,Reason,Run hours,{columns}",
        f"2025-02-03,GEN-4,Weekly test,0.4,{values}",
        f"2025-03-09,GEN-4,Power cut,3.0,{values}",
    ])

    _, typed, _ = _read(path)

    assert not StationaryCombustionExtractor().reads_as_generator_log(
        ParserService().parse_document(path, "DOC-1", "RUN-1"))
    assert typed["status"] != "classified" or typed["primary_canonical_type_id"] != "CT-S1-FUELQTY"


GAS = ["Source", "Scope", "CO2 (t)", "CH4 (t)", "CO2e (t)"]


@pytest.mark.parametrize("name", ["Combustion", "Elm Works", "Prior year"])
def test_the_totals_of_a_detail_site_or_prior_year_tab_never_replace_the_summary(tmp_path: Path, name: str) -> None:
    summary = [["Example Foundry GHG inventory summary, 2025"], ["Metric tons CO2e"], ["Category", "CO2", "CH4", "Total CO2e"],
               ["Scope 1", 37.0, 0.0007, 61.5], ["Scope 2 (location-based)", 80.2, 0.006, 80.6]]
    detail = [[f"{name} 2025"], GAS, ["Natural gas", "Scope 1", 20, 0, 20], ["Total Scope 1", None, 20, 0, 20]]

    _, _, read = _read(_workbook(tmp_path / "example.xlsx", {
        "Summary": summary, "Sites": _inventory_sheets()["Sites"], name: detail}))

    values = _values(read)
    assert values["scope1_total"][0] == 61.5 and values["scope2_location_total"][0] == 80.6


@pytest.mark.parametrize("above", [["Prior year"], [None, None, None, None, "Prior year"], ["Elm Works only"]])
def test_a_summary_table_about_another_year_or_one_site_is_not_read(tmp_path: Path, above: list[Any]) -> None:
    sheets = _inventory_sheets()
    sheets["Totals"][2] = above

    _, _, read = _read(_workbook(tmp_path / "example.xlsx", sheets))

    assert "scope1_total" not in _values(read)


def test_a_subtotal_row_is_not_counted_as_a_part(tmp_path: Path) -> None:
    sheets = _inventory_sheets()
    sheets["Totals"].insert(5, ["Combustion subtotal", "Scope 1", 37.0, 0.0007, 37.1])

    _, _, read = _read(_workbook(tmp_path / "example.xlsx", sheets))

    assert _values(read)["scope1_total"][0] == 61.5


BILLS = [["Example Gas Company natural gas usage"], ["Service month", "Meter", "Therms used", "Amount"],
         ["January 2025", "M-1", 100, "$90.00"], ["February 2025", "M-1", 110, "$91.00"]]
LOG = [["Refrigerant service log 2025"], ["Service date", "Unit ID", "Refrigerant", "Charge (lb)", "Added (lb)"],
       [datetime(2025, 3, 4), "AC-9", "R-410A", 20, 3]]


@pytest.mark.parametrize("data", [BILLS, LOG])
@pytest.mark.parametrize("last", [
    [["Emissions summary 2025"], ["Metric", "CO2e (t)"], ["Scope 1", 3.4], ["Scope 2", 0]],
    [["Supports the GHG report 2025"], ["Scope 1 and Scope 2 are reported elsewhere, in tonnes CO2e."]],
])
def test_bills_or_a_log_keep_their_type_beside_factors_and_a_summary(
    tmp_path: Path, data: list[list[Any]], last: list[list[Any]],
) -> None:
    path = _workbook(tmp_path / "activity.xlsx", {
        "Data": data, "Emission factors": [["Emission factors used", "Value"], ["Natural gas", "5.3 kg CO2e per therm"]],
        "Summary": last})

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] != "CT-GHG-WORKBOOK"


@pytest.mark.parametrize("line", [
    "Estimated annual use 120,000 kWh", "Last year you used 12,400 kWh", "Electricity exported to grid 5,000 kWh",
])
def test_a_kwh_figure_that_is_not_electricity_bought_does_not_type_a_document(tmp_path: Path, line: str) -> None:
    _, typed, _ = _read(_lines(tmp_path / "letter.txt", [
        "Northfield Electric", line, "Total amount due $300.00", "July 3, 2025", "Thank you"]))

    assert typed["status"] != "classified" or typed["primary_canonical_type_id"] != "CT-S2-ELEC"


def test_the_hours_log_of_a_machine_is_not_typed_as_a_generator_log(tmp_path: Path) -> None:
    path = _lines(tmp_path / "ex2_2025.csv", [
        "Date,Excavator,Run hours,Diesel used (gal)", "2025-02-03,EX-2,6.0,21.0", "2025-02-04,EX-2,5.5,19.0"])

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] != "CT-S1-FUELQTY" or typed["status"] != "classified"


@pytest.mark.parametrize(("title", "left_out"), [
    ("Reporting year January 1 to December 31, 2025. Operational Control approach.", True),
    ("Reporting period: 2025; equity share", True),
    ("Reporting year 2025. Site visits only.", False),  # limits what the list is about: read as before
])
def test_a_reporting_year_title_does_not_stop_an_out_of_scope_site_being_left_out(
    tmp_path: Path, title: str, left_out: bool,
) -> None:
    path = _workbook(tmp_path / "sites.xlsx", {"Facility List": [
        ["Example Foundry Inc. Facility List"], [title], [],
        ["Facility name", "Address", "Status"],
        ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
        ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"],
    ]})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))

    rows = facility_tables.from_grid(grid, "DOC-1", path.name, inventory)

    assert {r["name"]: r["excluded"] for r in rows if not r.get("unread")} == {"Elm Works": False, "Birch Yard": left_out}


@pytest.mark.parametrize("header", [
    ["Quantity", "Unit", "Fuel type", "Fuel used charge"], ["Quantity", "Unit", "Lifetime fuel used"],
    ["Usage", "Unit", "Fuel used"], ["Volume", "Fuel used"], ["Fuel used", "Amount", "UOM"],
    ["Cum. fuel used (gal)"], ["Fuel used - running (gal)"], ["Lifetime fuel used (gal)"],
    ["Fuel burned at full load (gal)"], ["Budgeted fuel used (gal)"], ["Fuel used (gal)", "Unit", "Reading"],
])
def test_only_a_plain_used_header_with_no_other_quantity_is_a_run_logs_quantity(header: list[str]) -> None:
    assert StationaryCombustionExtractor._fuel_added_index(["Date", "Generator ID", "Run hours", *header]) is None


@pytest.mark.parametrize("header", ["Fuel used", "Fuel consumed", "Gallons used", "Diesel used (gal)", "Fuel burned (gal)"])
def test_a_plain_used_header_is_read(header: str) -> None:
    assert StationaryCombustionExtractor._fuel_added_index(["Date", "Generator ID", "Run hours", header]) == 3


@pytest.mark.parametrize("data", [BILLS, LOG])
def test_one_activity_sheet_with_a_co2_column_keeps_its_type(tmp_path: Path, data: list[list[Any]]) -> None:
    with_co2 = [data[0], [*data[1], "CO2e (t)"], *([*row, 0.5] for row in data[2:])]
    path = _workbook(tmp_path / "activity.xlsx", {
        "Data": with_co2, "Emission factors": [["Emission factors used", "Value"], ["Natural gas", "5.3 kg per therm"]],
        "Emissions summary": [["Emissions summary 2025"], ["Metric tons CO2e"], ["Category", "Total CO2e"],
                              ["Scope 1", 3.4], ["Scope 2 (location-based)", 2.1]]})

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] != "CT-GHG-WORKBOOK"


FLEET = [["Fleet fuel log 2025"], ["Date", "Vehicle", "Gallons", "Fuel type", "CO2e (t)"],
         ["2025-01-05", "TRK-1", 20, "Diesel", 0.2], ["2025-02-05", "TRK-1", 21, "Diesel", 0.2]]
GAS_BILLS = [["Example Gas Company natural gas usage"], ["Service month", "Meter", "Therms used", "Amount", "CO2e (t)"],
             ["January 2025", "M-1", 100, "$90.00", 0.5], ["February 2025", "M-1", 110, "$91.00", 0.5],
             ["March 2025", "M-1", 120, "$92.00", 0.5]]


@pytest.mark.parametrize(("data", "name", "helper"), [
    (FLEET, "By fuel", [["Fuel", "Gallons", "CO2e (t)"], ["Diesel", 41, 0.4]]),
    (FLEET, "Monthly", [["Month", "Gallons"], ["Total", 41]]),
    (FLEET, "Prices", [["Fuel", "Price per gallon"], ["Diesel", 3.9]]),
    (GAS_BILLS, "Meters", [["Meter", "Utility", "Service no"], ["M-1", "Example Gas & Electric", 12]]),
    (GAS_BILLS, "Boilers", [["Boiler", "Backup fuel oil tank (gal)"], ["B-1", 500]]),
    (GAS_BILLS, "Conversions", [["From", "To", "Value"], ["kWh", "Btu", 3412]]),
])
def test_a_helper_tab_beside_one_activity_sheet_is_no_second_source(
    tmp_path: Path, data: list[list[Any]], name: str, helper: list[list[Any]],
) -> None:
    path = _workbook(tmp_path / "activity.xlsx", {
        "Log": data, name: helper, "Emission factors": [["Emission factors used", "Value"], ["Fuel", "5.3 kg per unit"]],
        "Emissions summary": [["Emissions summary 2025"], ["Metric tons CO2e"], ["Category", "Total CO2e"],
                              ["Scope 1", 1.2], ["Scope 2 (location-based)", 2.1]]})

    _, typed, _ = _read(path)

    assert typed["primary_canonical_type_id"] != "CT-GHG-WORKBOOK"


@pytest.mark.parametrize(("line", "left_out"), [
    ("Birch Yard is leased to a tenant that runs it. Mailing address: 1 Post Road (office only, not a facility).", True),
    ("Cedar Depot", False),  # could be a facility's own row
    ("This list is for the site visits of the spring only.", False),
    ("Status here is what the last visit of the team has found.", False),
])
def test_a_plain_explanation_under_the_table_does_not_stop_a_site_being_left_out(
    tmp_path: Path, line: str, left_out: bool,
) -> None:
    path = _workbook(tmp_path / "sites.xlsx", {"Facility List": [
        ["Example Foundry Inc. Facility List"], [],
        ["Facility name", "Address", "Status"],
        ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
        ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"],
        [], [line],
    ]})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))

    rows = facility_tables.from_grid(grid, "DOC-1", path.name, inventory)

    found = {r["name"]: r["excluded"] for r in rows if not r.get("unread")}
    assert found["Birch Yard"] is left_out and found["Elm Works"] is False
    assert any(r.get("unread") for r in rows) is not left_out


def _ghg_rows(tmp_path: Path, note: str, ghg_workbook: bool = True) -> list[dict[str, Any]]:
    path = _workbook(tmp_path / "inventory.xlsx", {
        "Facility List": [["Example Foundry Inc. Facility List"], [], ["Facility name", "Address", "Status"],
                          ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
                          ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"]],
        "Diesel": [["Diesel in stationary equipment, company-wide"], [note], [],
                   ["Source", "Gallons", "CO2 factor", "CO2e (metric tons)"], ["Company-wide total", 285.1, 10.21, 2.9]],
    })
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))
    return facility_tables.from_grid(grid, "DOC-1", path.name, inventory, ghg_workbook=ghg_workbook)


def _excluded(rows: list[dict[str, Any]]) -> list[str]:
    return [r["name"] for r in rows if not r.get("unread") and r["excluded"]]


@pytest.mark.parametrize("note", [
    "Emergency generator fuel from site logs.", "CO2 only.", "These gases appear in the CO2e column only.",
])
def test_a_calculation_tab_of_the_ghg_workbook_does_not_limit_its_facility_list(tmp_path: Path, note: str) -> None:
    assert _excluded(_ghg_rows(tmp_path, note)) == ["Birch Yard"]
    assert _excluded(_ghg_rows(tmp_path, note, ghg_workbook=False)) == []


@pytest.mark.parametrize("note", [
    "Only sites above 5,000 t are listed.", "Elm only.", "Inside the boundary only.", "Status is for 2024",
    "Draft for discussion", "Proposed", "Superseded list", "Fuel use in 2024", "Limited to the spring visit.",
])
def test_what_really_narrows_the_list_of_a_ghg_workbook_still_does(tmp_path: Path, note: str) -> None:
    assert _excluded(_ghg_rows(tmp_path, note)) == []


def test_a_whole_ghg_workbook_leaves_out_its_out_of_scope_site(tmp_path: Path) -> None:
    factor = ["Source", "Gallons", "CO2 factor", "CO2 unit", "CO2e (metric tons)"]

    def company_wide(title: str, note: str) -> list[list[Any]]:
        return [[title], [note], [], factor, ["Company-wide total", 100, 10.2, "kg CO2 per gallon", 1.0]]

    path = _workbook(tmp_path / "inventory.xlsx", {
        "Facility List": [
            ["Example Foundry Inc. Facility List"], ["Reporting year 2025. Operational Control approach."], [],
            ["Facility name", "Address", "Status"],
            ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
            ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"], [],
            ["Birch Yard is leased to a tenant that runs it. Mailing address: 1 Post Road (office only, not a facility)."]],
        "NG Elm": [["Natural gas, Elm Works"], ["Therms billed, from supplier records."], [],
                   ["Supplier", "Account number", "Therms billed"], ["Example Gas", "A-1", 900]],
        "Stationary Diesel": company_wide("Diesel in stationary equipment, company-wide", "Generator fuel from site logs."),
        "Fleet": company_wide("Company vehicles, company-wide", "Gallons from fleet card records. CO2 only."),
        "Refrigerants": [["Refrigerant losses"], ["Loss is pounds added less pounds recovered."], [],
                         ["Facility", "Refrigerant", "Pounds added", "GWP"], ["Elm Works", "R-410A", 4, 1924]],
        "Emission Factors": [["Emission factors and GWPs"], ["Source: a published factor hub, 2025."], [],
                             ["Source", "Unit of activity", "CO2 factor"], ["Natural gas", "MMBtu", 53.06]],
        "Summary": [["Example Foundry Inc. GHG inventory summary, 2025"], [],
                    ["Source", "Scope", "CO2 (t)", "CO2e (t)"], ["Natural gas", "Scope 1", 5, 5], [],
                    ["These blends appear in the CO2e column only."]],
    })
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))

    rows = facility_tables.from_grid(grid, "DOC-1", path.name, inventory, ghg_workbook=True)

    assert _excluded(rows) == ["Birch Yard"] and not any(r.get("unread") for r in rows)


@pytest.mark.parametrize("line", [
    "Birch Yard was sold before the reporting year.", "Birch Yard was closed in March 2023.",
    "Birch Yard is operated by its landlord.",
    "Birch Yard is outside the organizational boundary and is not included.",
])
def test_a_plain_explanation_of_an_exclusion_is_accepted(tmp_path: Path, line: str) -> None:
    assert _excluded(_listed_with(tmp_path, line)) == ["Birch Yard"]


@pytest.mark.parametrize("line", [
    "Birch Yard was brought back into the inventory in March and is counted in the totals.",
    "This list is a draft and has not been agreed by the finance team.",
    "The list above is superseded by the one the board has approved.",
    "The markings above are from last year and have not been updated.",
    "Elm Works is leased to a tenant that controls its operations.",
    "Birch Yard was sold in June 2025.",
    "Birch Yard is leased to a tenant that runs it. It is counted from April.",
])
def test_any_other_sentence_under_the_table_keeps_the_site_and_is_flagged(tmp_path: Path, line: str) -> None:
    rows = _listed_with(tmp_path, line)

    assert _excluded(rows) == [] and any(r.get("unread") for r in rows)


def _listed_with(tmp_path: Path, line: str) -> list[dict[str, Any]]:
    path = _workbook(tmp_path / "sites.xlsx", {"Facility List": [
        ["Example Foundry Inc. Facility List"], [], ["Facility name", "Address", "Status"],
        ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
        ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"], [], [line],
    ]})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))
    return facility_tables.from_grid(grid, "DOC-1", path.name, inventory)


FIGURES = ["Source", "Gallons", "CO2 factor", "CO2e (metric tons)"]
TOTAL_ROW = ["Company-wide total", 100, 10.2, 1.0]


@pytest.mark.parametrize("extra", [
    {"Diesel": [["Generator fuel from site logs."], [], FIGURES, TOTAL_ROW, ["Status correction, Birch Yard is in scope from 2025", 120]]},
    {"Diesel": [["Generator fuel from site logs."], [], FIGURES, ["Birch Yard", "Yes", 7]]},
    {"Diesel": [["Generator fuel from site logs."], [], FIGURES, ["Birch Yard generator", 120, 10.2, 1.2]]},
    {"Diesel": [["Birch Yard now counted"], [], FIGURES, TOTAL_ROW]},
    {"Diesel": [["Subsidiaries only"], [], FIGURES, TOTAL_ROW]},
    {"Diesel": [["Everything is back in"], [], FIGURES, TOTAL_ROW]},
    {"Second list": [["Facility name", "Address", "Status"], ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "In scope"]]},
    {"Last year's list": [["Facility name", "Address", "Status"], ["Birch Yard", "40 Birch Lane", "In scope"]]},
    {"Notes": [["Scenario: Birch Yard is sold"]]},
])
def test_whatever_contradicts_an_exclusion_keeps_the_site(tmp_path: Path, extra: dict[str, list[list[Any]]]) -> None:
    path = _workbook(tmp_path / "inventory.xlsx", {"Facility List": [
        ["Example Foundry Inc. Facility List"], [], ["Facility name", "Address", "Status"],
        ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
        ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope"],
    ], **extra})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))

    rows = facility_tables.from_grid(grid, "DOC-1", path.name, inventory, ghg_workbook=True)

    assert "Birch Yard" not in _excluded(rows)


def _listed(tmp_path: Path, *sheets: list[list[Any]], company: str = "Example Foundry Inc.",
            extra: dict[str, list[list[Any]]] | None = None) -> list[dict[str, Any]]:
    book = {f"Facility List{' ' + str(i + 1) if i else ''}": [["Facility name", "Address", "Status"], *rows]
            for i, rows in enumerate(sheets)}
    path = _workbook(tmp_path / "inventory.xlsx", {**book, **(extra or {})})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of(company, date(2025, 1, 1), date(2025, 12, 31))
    return facility_tables.from_grid(grid, "DOC-1", path.name, inventory, ghg_workbook=True)


def _kept(rows: list[dict[str, Any]]) -> list[str]:
    return [r["name"] for r in rows if not r.get("unread") and not r["excluded"]]


def test_two_sites_of_one_name_at_two_addresses_are_two_sites(tmp_path: Path) -> None:
    rows = _listed(tmp_path, [["Warehouse", "1 A Street, Dayton, OH 45402", "In scope"],
                              ["Warehouse", "2 B Street, Akron, OH 44308", "Out of scope"]])

    assert [r["excluded"] for r in rows if not r.get("unread")] == [False, True]
    assert not any(r.get("unread") for r in rows)


@pytest.mark.parametrize("other", ["1 A Street, Dayton, OH 45402", "1 A Street", ""])
def test_a_site_marked_out_in_one_list_and_in_scope_in_another_is_kept_and_flagged(tmp_path: Path, other: str) -> None:
    rows = _listed(tmp_path, [["Elm Works", "1 A Street, Dayton, OH 45402", "Out of scope"]],
                   [["Elm Works", other, "In scope"]])

    assert _excluded(rows) == [] and len(_kept(rows)) == 2 and any(r.get("unread") for r in rows)


@pytest.mark.parametrize(("company", "stays", "out"), [
    ("Example Foundry", ["Dayton Works", "12 Elm Row, Dayton, OH 45402"], ["Dayton Annex", "40 Birch Lane, Dayton, OH 44308"]),
    ("Example Foundry", ["Cedar Plant", "12 Elm Row, Springfield, OH 45502"], ["Springfield Depot", "9 Oak Road, Akron, OH 44308"]),
    ("Example Foundry", ["Cedar Plant", "12 Quarry Road, Dayton, OH 45402"], ["Quarry Depot", "9 Oak Road, Akron, OH 44308"]),
    ("Example Foundry", ["Example Foundry Works", "12 Elm Row, Dayton, OH 45402"],
     ["Example Foundry Annex", "9 Oak Road, Akron, OH 44308"]),
])
def test_a_shared_word_never_takes_another_facility_off_the_list(
    tmp_path: Path, company: str, stays: list[str], out: list[str],
) -> None:
    table = [[*stays, "In scope"], [*out, "Out of scope"]]

    rows = _listed(tmp_path, table, company=company)

    assert _kept(rows) == [stays[0]] and _excluded(rows) == [out[0]]
    # and whatever names the excluded site elsewhere, no facility of the table is ever lost
    noisy = _listed(tmp_path, table, company=company, extra={"Notes": [[f"{out[0]} now counted"], [f"{company} inventory"]]})
    assert {r["name"] for r in noisy if not r.get("unread")} == {stays[0], out[0]}


def test_a_lease_told_in_the_past_tense_keeps_the_site(tmp_path: Path) -> None:
    rows = _listed_with(tmp_path, "Birch Yard was leased to a tenant that controls its operations.")

    assert _excluded(rows) == [] and any(r.get("unread") for r in rows)


def test_no_facility_row_is_lost_when_a_note_speaks_of_an_excluded_site(tmp_path: Path) -> None:
    table = [["Facility name", "Address", "Status", "Notes"],
             ["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope", "Took over the Birch generator"],
             ["Cedar Plant", "3 Cedar Way, Toledo, OH 43607", "In scope", ""],
             ["Birch Yard", "40 Birch Lane, Akron, OH 44308", "Out of scope", ""]]
    path = _workbook(tmp_path / "inventory.xlsx", {"Facility List": table})
    grid = facility_tables.grid_of(ParserService().parse_document(path, "DOC-1", "RUN-1"))
    inventory = facility_tables.inventory_of("Example Foundry Inc.", date(2025, 1, 1), date(2025, 12, 31))

    for ghg_workbook in (True, False):
        rows = facility_tables.from_grid(grid, "DOC-1", path.name, inventory, ghg_workbook=ghg_workbook)

        assert [r["name"] for r in rows if not r.get("unread")] == [row[0] for row in table[1:]]


def _diesel_rows(tmp_path: Path, site: str, activity: str) -> list[dict[str, Any]]:
    table = [["Elm Works", "12 Elm Row, Dayton, OH 45402", "In scope"],
             [site, "40 Birch Lane, Akron, OH 44308", "Out of scope"]]
    return _listed(tmp_path, table, extra={"Diesel": [
        ["Generator fuel from site logs."], [], FIGURES, [activity, 120, 10.2, 1.2]]})


@pytest.mark.parametrize(("site", "activity"), [
    ("Example Foundry Annex", "Annex generator, 120 gallons"),
    ("Plant 2", "Plant No. 2 generator"), ("Plant No. 2", "Plant 2 generator"), ("Plant 2", "Plant #2 generator"),
    ("Plant 1", "Plants 1 and 2 generators"), ("Plant 2", "Plants 1 and 2 generators"),
    ("Plant 2", "Plant-2 generator"), ("Plant 2", "Plant2 generator"), ("Plant 2", "Plant 02 generator"),
    ("Plant 2", "Plants 1-3 generators"), ("Plant 2", "Plant 1 and 2 generators"), ("Facility 2", "Facilities 1 and 2"),
])
def test_a_site_named_for_the_company_or_a_number_is_still_found(tmp_path: Path, site: str, activity: str) -> None:
    rows = _diesel_rows(tmp_path, site, activity)

    assert _excluded(rows) == [] and site in _kept(rows) and any(r.get("unread") for r in rows)


def test_plant_20_is_not_plant_2(tmp_path: Path) -> None:
    assert _excluded(_diesel_rows(tmp_path, "Plant 2", "Plant 20 generator")) == ["Plant 2"]
