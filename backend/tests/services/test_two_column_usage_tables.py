"""A usage table of only two columns (a label and a quantity with a unit) is read; a two-column table that is not
usage is not. All data is invented and hand-worked."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.adapters.parsers.excel_parser import parser_output_from_sheets
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-FUELQTY")


def _book(*sheets: tuple[str, list[list[Any]]]) -> dict[str, Any]:
    built = [(n, [[(f"{'ABCDEFGHIJ'[j]}{i + 1}" if v is not None else None, v) for j, v in enumerate(r)]
                  for i, r in enumerate(rows)]) for n, rows in sheets]
    return parser_output_from_sheets(built, parser_name="openpyxl", document_id="DOC-1", processing_run_id="R")


def _quantities(book: dict[str, Any], targets: list[dict]) -> list[dict]:
    outcome = StationaryCombustionExtractor().extract(book, targets, "EV-1")
    return [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


def test_undated_two_sites_are_both_read_and_reviewed(targets: list[dict]) -> None:
    def site(name: str) -> tuple[str, list[list[Any]]]:
        return name, [["Facility", f"{name} Plant"], [], ["Product", "Gallons"], ["Diesel", 100], ["Diesel", 70]]

    q = _quantities(_book(site("North"), site("South")), targets)
    assert [float(c["normalized_value"]) for c in q] == [100, 70, 100, 70]  # 340: both sites read
    assert all(c.get("review_status", "pending") != "accepted" for c in q)  # nothing is auto-accepted
    # The sheets print the same rows, so one is flagged for a person to check; the other is not.
    flagged = [c for c in q if "possible_double_count" in c["validation_flags"]]
    assert len(flagged) == 2
    assert sum(float(c["normalized_value"]) for c in q if c not in flagged) == 170


def test_month_therms_twelve_rows(targets: list[dict]) -> None:
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December"]
    rows = [["Month", "Therms"]] + [[m, 10 * (i + 1)] for i, m in enumerate(months)]
    q = _quantities(_book(("Gas", rows)), targets)
    assert len(q) == 12
    # 10 * (1 + ... + 12) = 780 therms, kept as read in the raw value; normalised to MMBtu at 0.1 per therm = 78
    assert sum(float(c["raw_value"]) for c in q) == 780
    assert sum(float(c["normalized_value"]) for c in q) == pytest.approx(78, rel=1e-12)


def test_product_gallons_with_a_total_row_does_not_count_the_total(targets: list[dict]) -> None:
    rows = [["Product", "Gallons"], ["Diesel", 100], ["Propane", 40], ["Total", 140]]
    q = _quantities(_book(("Fuel", rows)), targets)
    assert [float(c["normalized_value"]) for c in q] == [100, 40]


def test_fuel_quantity_gal(targets: list[dict]) -> None:
    rows = [["Fuel", "Quantity (gal)"], ["Diesel", 60], ["Propane", 25]]
    q = _quantities(_book(("Fuel", rows)), targets)
    assert [float(c["normalized_value"]) for c in q] == [60, 25]


@pytest.mark.parametrize("rows", [
    [["Item", "Notes"], ["Generator", "serviced in March"], ["Boiler", 12]],
    [["Name", "Phone"], ["Ada Example", 5550100], ["Ben Example", 5550101]],
    [["Item", "Quantity"], ["Total", 140]],  # a totals-only summary
    [["Product", "Unit"], ["Diesel", "gal"]],
    [["Item", "Notes"], ["Diesel", 100], ["Propane", 40]],
    [["Fuel", "kg CO2 per gallon"], ["Diesel", 10.21], ["Propane", 5.72]],  # an emission-factor table
    [["Fuel", "MMBtu per Mcf"], ["Natural Gas", 1.026]],  # a conversion table
    [["Fuel", "HHV (Btu/gal)"], ["Diesel", 138000]],
    [["Fuel", "Emissions (kg CO2)"], ["Diesel", 1021]],
])
def test_two_column_tables_that_are_not_usage_are_not_read(targets: list[dict], rows: list[list[Any]]) -> None:
    assert _quantities(_book(("Sheet1", rows)), targets) == []


def test_a_two_column_summary_above_the_detail_does_not_replace_it(targets: list[dict]) -> None:
    detail = [["Date", "Equipment", "Product", "Gallons"], ["2024-01-05", "G1", "Diesel", 100],
              ["2024-02-05", "G1", "Diesel", 70]]
    book = _book(("Log", [["Product", "Gallons"], ["Diesel", 170], [], *detail]))
    q = _quantities(book, targets)
    assert [float(c["normalized_value"]) for c in q] == [100, 70]  # the dated detail, not the 170 summary


@pytest.mark.parametrize("month_cells, expected", [
    (["2024-01", "2024-02"], [("2024-01-01", "2024-01-31"), ("2024-02-01", "2024-02-29")]),
    (["January 2024", "Feb 2024"], [("2024-01-01", "2024-01-31"), ("2024-02-01", "2024-02-29")]),
])
def test_a_month_column_gives_each_record_its_period(targets: list[dict], month_cells: list[str],
                                                     expected: list[tuple[str, str]]) -> None:
    rows = [["Diesel deliveries"], ["Month", "Gallons"], [month_cells[0], 100], [month_cells[1], 80]]
    outcome = StationaryCombustionExtractor().extract(_book(("Log", rows)), targets, "EV-1")
    by = {(c["record_index"], c["field_name"]): c["normalized_value"] for c in outcome.candidates}
    for index, (start, end) in enumerate(expected, start=1):
        assert by[(index, "service_period_start")] == start
        assert by[(index, "service_period_end")] == end


def test_a_year_column_gives_the_whole_year(targets: list[dict]) -> None:
    rows = [["Year", "Total gallons"], ["2023", 1500], ["2024", 1700]]
    outcome = StationaryCombustionExtractor().extract(_book(("Summary", [["Diesel"], *rows])), targets, "EV-1")
    by = {(c["record_index"], c["field_name"]): c["normalized_value"] for c in outcome.candidates}
    assert (by[(1, "service_period_start")], by[(1, "service_period_end")]) == ("2023-01-01", "2023-12-31")
    assert (by[(2, "service_period_start")], by[(2, "service_period_end")]) == ("2024-01-01", "2024-12-31")
    assert [by[(1, "activity_quantity")], by[(2, "activity_quantity")]] == [1500, 1700]


def test_electricity_stays_on_three_or_more_columns() -> None:
    from backend.app.services.electricity_extractor import ElectricityExtractor

    ct = ElectricityExtractor.CANONICAL_TYPE_ID
    found = ExtractionTargetService().get_targets_for_canonical_type(ct)
    book = _book(("Elec", [["Electricity usage"], ["Month", "kWh"], ["2024-01", 5000], ["2024-02", 4500]]))
    outcome = ElectricityExtractor().extract(book, found, "EV-1")
    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity"
                and c["normalized_value"] is not None and c.get("record_index")]


def test_a_per_delivery_or_hhv_basis_quantity_on_a_wider_table_is_still_read(targets: list[dict]) -> None:
    per = [["Date", "Product", "Gallons per delivery"], ["2024-01-05", "Diesel", 100], ["2024-02-05", "Diesel", 70]]
    assert [float(c["normalized_value"]) for c in _quantities(_book(("Log", per)), targets)] == [100, 70]
    hhv = [["Date", "Fuel", "MMBtu (HHV basis)"], ["2024-01-05", "Natural Gas", 91], ["2024-02-05", "Natural Gas", 64]]
    assert [float(c["normalized_value"]) for c in _quantities(_book(("Log", hhv)), targets)] == [91, 64]


def test_a_rate_over_time_is_not_the_quantity(targets: list[dict]) -> None:
    rows = [["Billing Period", "Therms", "Usage per day", "Days"], ["2024-01", 500, 16.1, 31], ["2024-02", 450, 15.5, 29]]
    q = _quantities(_book(("Log", rows), ("x", [["Natural gas"]])), targets)
    assert sum(float(c["raw_value"]) for c in q) == 950  # the therms, not the 16.1 + 15.5 rate


def test_a_fiscal_year_label_stays_undated(targets: list[dict]) -> None:
    rows = [["Diesel"], ["Fiscal Year", "Gallons"], ["FY2024", 1700], ["2023-24", 1500]]
    outcome = StationaryCombustionExtractor().extract(_book(("Summary", rows)), targets, "EV-1")
    assert not [c for c in outcome.candidates if c["field_name"] == "service_period_start" and c["normalized_value"]]


def _periods(book: dict[str, Any], targets: list[dict]) -> list[tuple[Any, Any, Any]]:
    outcome = StationaryCombustionExtractor().extract(book, targets, "EV-1")
    by = {(c["record_index"], c["field_name"]): c["normalized_value"] for c in outcome.candidates}
    count = max((i for i, _ in by if i), default=0)
    return [(by.get((i, "activity_quantity")), by.get((i, "service_period_start")), by.get((i, "service_period_end")))
            for i in range(1, count + 1)]


def test_month_names_take_the_year_the_document_names(targets: list[dict]) -> None:
    rows = [["Diesel deliveries"], ["Reporting Period: 2024"], ["Month", "Gallons"], ["January", 100],
            ["February", 80], ["Total", 180]]
    assert _periods(_book(("Diesel", rows)), targets) == [
        (100, "2024-01-01", "2024-01-31"), (80, "2024-02-01", "2024-02-29")]


def test_quarters_take_the_year_the_document_names(targets: list[dict]) -> None:
    rows = [["Propane deliveries"], ["Reporting Period: 2023"], ["Quarter", "Gallons"], ["Q1", 25200], ["Q2", 26400],
            ["Q3", 27000], ["Q4", 28000], ["Annual", 106600]]
    assert _periods(_book(("Propane", rows)), targets) == [
        (25200, "2023-01-01", "2023-03-31"), (26400, "2023-04-01", "2023-06-30"),
        (27000, "2023-07-01", "2023-09-30"), (28000, "2023-10-01", "2023-12-31")]


def test_dryer_quarters_with_their_own_year_and_the_unit_in_the_header(targets: list[dict]) -> None:
    rows = [["Propane Malt/Grain Dryer DRY-001"], ["Reporting Period: 2023 Annual"], ["Quarter", "Propane (gal)"],
            ["Q1 2023", 25200], ["Q2 2023", 26400], ["Q3 2023", 27000], ["Q4 2023", 28000], ["Annual", 106600]]
    out = _periods(_book(("DRY-001", rows)), targets)
    assert [q for q, _, _ in out] == [25200, 26400, 27000, 28000]
    assert out[0][1:] == ("2023-01-01", "2023-03-31") and out[3][1:] == ("2023-10-01", "2023-12-31")


def test_a_second_sheet_of_month_names_is_dated(targets: list[dict]) -> None:
    head = ["Date", "Equipment", "Product", "Gallons"]
    north = [["Facility", "North Plant"], [], head, ["2024-01-05", "G1", "Diesel", 100], ["2024-02-05", "G1", "Diesel", 50]]
    south = [["Facility", "South Plant"], ["Reporting Period: 2024"], ["Diesel"], ["Month", "Gallons"],
             ["January", 30], ["February", 20]]
    out = _periods(_book(("North", north), ("South", south)), targets)
    assert out[2:] == [(30, "2024-01-01", "2024-01-31"), (20, "2024-02-01", "2024-02-29")]


def test_a_quarter_subtotal_under_its_months_is_not_counted(targets: list[dict]) -> None:
    rows = [["Natural gas"], ["Reporting Period: 2024"], ["Period", "Therms"], ["January", 100], ["February", 90],
            ["March", 80], ["Q1", 270]]
    q = _quantities(_book(("Gas", rows)), targets)
    assert sum(float(c["raw_value"]) for c in q) == 270  # the three months, not 540


@pytest.mark.parametrize("label, start, end", [
    ("2024-01-05 to 2024-02-04", "2024-01-05", "2024-02-04"),
    ("01/05/2024 - 02/04/2024", "2024-01-05", "2024-02-04"),
    ("2024-01-31", "2024-01-31", "2024-01-31"),
])
def test_a_period_column_of_real_dates_is_dated(targets: list[dict], label: str, start: str, end: str) -> None:
    rows = [["Diesel deliveries"], ["Billing Period", "Gallons"], [label, 100], ["2024-02-05 to 2024-03-04", 80]]
    out = _periods(_book(("Diesel", rows)), targets)
    assert out[0] == (100, start, end)
