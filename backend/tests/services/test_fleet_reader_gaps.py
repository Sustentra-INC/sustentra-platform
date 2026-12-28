"""Fleet fuel reader gaps (fictional statements and logs): the date of a fuel-card line in every common form, a line
with no date taking its statement's cycle (flagged), DEF and other non-fuel lines never becoming fuel, the fuel a
vehicle log names, the exact biodiesel blend, and a quantity that is never the price or the amount."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import (
    CYCLE_YEAR_END,
    PERIOD_FROM_CYCLE,
    MobileCombustionExtractor,
    normalize_mobile_fuel,
    parse_biofuel_blend,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


HEADER = """WEX Fleet Card Statement
Customer: Brindle Foods LLC
Billing period 03/01/2025 - 03/31/2025
"""
COLUMNS = "Date  Card  Vehicle  Product  Gallons  Price  Amount\n"


def _records(targets: list[dict], outcome: Any) -> dict[int | None, dict[str, dict]]:
    records: dict[int | None, dict[str, dict]] = {}
    for candidate in outcome.candidates:
        records.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate
    return records


def _read(targets: list[dict], text: str) -> dict[int | None, dict[str, dict]]:
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    assert outcome.halt_reason is None, outcome.halt_reason
    return _records(targets, outcome)


def _halt(targets: list[dict], text: str) -> str | None:
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    return outcome.halt_reason["code"] if outcome.halt_reason else None


def _sheet(tmp_path: Path, rows: list[list[Any]]) -> dict:
    path = tmp_path / "log.xlsx"
    workbook = openpyxl.Workbook()
    for row in rows:
        workbook.active.append(row)
    workbook.save(path)
    return ExcelParser().parse(path, "D", "R")


def _sheet_read(targets: list[dict], tmp_path: Path, rows: list[list[Any]]) -> dict[int | None, dict[str, dict]]:
    outcome = MobileCombustionExtractor().extract(_sheet(tmp_path, rows), targets, "EV")
    assert outcome.halt_reason is None, outcome.halt_reason
    return _records(targets, outcome)


def _column(records: dict[int | None, dict[str, dict]], field: str) -> list[Any]:
    return [r[field]["normalized_value"] if field in r else None
            for _, r in sorted(records.items(), key=lambda kv: kv[0] or 0)]


# --- 1. the date of a card line, in every common form -----------------------------------------------------------------
@pytest.mark.parametrize(("first", "second"), [
    ("03/04", "03/09"),
    ("03/04/25", "03/09/25"),
    ("03/04/2025", "03/09/2025"),
    ("2025-03-04", "2025-03-09"),
    ("04-Mar", "09-Mar"),
    ("4 Mar", "9 Mar"),
    ("04MAR", "09MAR"),
    ("Mar 4", "Mar 9"),
    ("Mar-04", "Mar-09"),
    ("04-Mar-25", "09-Mar-25"),
    ("4 Mar 2025", "9 Mar 2025"),
    ("Mar 4, 2025", "Mar 9, 2025"),
])
def test_a_card_line_date_is_read_in_every_common_form(targets: list[dict], first: str, second: str) -> None:
    records = _read(targets, HEADER + COLUMNS
                    + f"{first}  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
                    + f"{second}  ****1111  T-12  Diesel  40.0  3.50  140.00\n")

    assert _column(records, "transaction_date") == ["2025-03-04", "2025-03-09"]
    assert not any(PERIOD_FROM_CYCLE in c["validation_flags"] for r in records.values() for c in r.values())


@pytest.mark.parametrize("lines", [
    ["04  Mar  ****1111  T-12  Diesel  50.5  3.50  176.75", "09  Mar  ****1111  T-12  Diesel  40.0  3.50  140.00"],
    ["Mar  04  ****1111  T-12  Diesel  50.5  3.50  176.75", "Mar  09  ****1111  T-12  Diesel  40.0  3.50  140.00"],
    ["Mar  04  2025  ****1111  T-12  Diesel  50.5  3.50  176.75", "Mar  09  2025  ****1111  T-12  Diesel  40.0  3.50  140.00"],
    ["03/04  2025  ****1111  T-12  Diesel  50.5  3.50  176.75", "03/09  2025  ****1111  T-12  Diesel  40.0  3.50  140.00"],
])
def test_a_date_split_across_cells_is_one_date(targets: list[dict], lines: list[str]) -> None:
    records = _read(targets, HEADER + COLUMNS + "\n".join(lines) + "\n")

    assert _column(records, "transaction_date") == ["2025-03-04", "2025-03-09"]
    assert _column(records, "activity_quantity") == [50.5, 40]


def test_month_and_day_columns_are_one_date(targets: list[dict]) -> None:
    records = _read(targets, HEADER + "Month  Day  Card  Vehicle  Product  Gallons  Price  Amount\n"
                    "03  04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
                    "03  09  ****1111  T-12  Diesel  40.0  3.50  140.00\n")

    assert _column(records, "transaction_date") == ["2025-03-04", "2025-03-09"]
    assert _column(records, "activity_quantity") == [50.5, 40]


def test_numbers_beside_a_month_name_are_not_a_date(targets: list[dict]) -> None:
    # "Mar" in a merchant name, "2025" a plain number of gallons: nothing is joined into a date
    records = _read(targets, HEADER + "Date  Card  Vehicle  Product  Gallons  Price  Amount\n"
                    "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
                    "03/09  ****1111  T-12  Diesel  2025  3.50  7087.50\n")

    assert _column(records, "transaction_date") == ["2025-03-04", "2025-03-09"]


def test_a_short_date_outside_the_statement_is_not_moved_into_it(targets: list[dict]) -> None:
    text = (HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
            "09-Aug  ****1111  T-12  Diesel  40.0  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    dates = _column(_records(targets, outcome), "transaction_date")

    assert dates[0] == "2025-03-04"
    assert "2025-08-09" not in dates  # the line is held with a note, not dated into the statement
    assert any("09-Aug" in note and "not read as a purchase" in note for note in outcome.notes)


# --- 1b. a line with no date takes the statement cycle, flagged ----------------------------------------------------------
def test_a_line_with_no_date_takes_the_statement_cycle_and_says_so(targets: list[dict]) -> None:
    text = (HEADER + "Card  Vehicle  Product  Gallons  Price  Amount\n"
            "****1111  T-12  Diesel  50.5  3.50  176.75\n****1111  T-13  Diesel  40.0  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    records = _records(targets, outcome)

    assert _column(records, "transaction_date") == ["2025-03-01", "2025-03-01"]
    for record in records.values():
        assert PERIOD_FROM_CYCLE in record["transaction_date"]["validation_flags"]
        assert PERIOD_FROM_CYCLE in record["activity_quantity"]["validation_flags"]
        assert CYCLE_YEAR_END not in record["transaction_date"]["validation_flags"]
    assert any("statement cycle 2025-03-01 to 2025-03-31" in note for note in outcome.notes)


def test_a_cycle_over_a_year_end_is_flagged_on_a_line_with_no_date(targets: list[dict]) -> None:
    text = ("NorthStar Fleet Statement\nCustomer: Brindle Foods LLC\nCycle  12/20/24 to 01/19/25\n"
            "Card  Vehicle  Product  Gallons  Price  Amount\n"
            "****1111  T-12  Diesel  50.5  3.50  176.75\n****1111  T-13  Diesel  40.0  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    records = _records(targets, outcome)

    for record in records.values():
        assert PERIOD_FROM_CYCLE in record["transaction_date"]["validation_flags"]
        assert CYCLE_YEAR_END in record["transaction_date"]["validation_flags"]
    assert any("over a year end" in note for note in outcome.notes)


def test_a_dated_line_over_a_year_end_gets_its_own_year(targets: list[dict]) -> None:
    text = ("NorthStar Fleet Statement\nCustomer: Brindle Foods LLC\nCycle  12/20/24 to 01/19/25\n" + COLUMNS
            + "12/26  ****1111  T-12  Diesel  50.5  3.50  176.75\n01/02  ****1111  T-13  Diesel  40.0  3.50  140.00\n")
    records = _read(targets, text)

    assert _column(records, "transaction_date") == ["2024-12-26", "2025-01-02"]
    assert not any(PERIOD_FROM_CYCLE in c["validation_flags"] for r in records.values() for c in r.values())


def test_a_statement_date_or_due_date_is_not_a_cycle(targets: list[dict]) -> None:
    text = ("WEX Fleet Card Statement\nCustomer: Brindle Foods LLC\nStatement period  due date 04/20/2025  04/02/2025\n"
            "Card  Vehicle  Product  Gallons  Price  Amount\n"
            "****1111  T-12  Diesel  50.5  3.50  176.75\n****1111  T-13  Diesel  40.0  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not any(PERIOD_FROM_CYCLE in c["validation_flags"] for c in outcome.candidates)


# --- 2. DEF and other non-fuel lines never become fuel ------------------------------------------------------------------
@pytest.mark.parametrize("product", [
    "DEF", "Def", "AdBlue", "Ad Blue", "Blue DEF", "Diesel Exhaust Fluid", "Diesel Exh Fluid", "DEF Fluid", "DEF-Bulk",
    "Exhaust Fluid", "Urea", "Diesel (DEF)", "Diesel Fuel Filter",
    "Car Wash", "Oil Change", "Motor Oil", "Parts", "Coolant", "Windshield Washer Fluid", "Grease",
])
def test_a_non_fuel_line_creates_no_fuel_record(targets: list[dict], product: str) -> None:
    records = _read(targets, HEADER + COLUMNS
                    + "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
                    + f"03/05  ****1111  T-12  {product}  5.0  3.50  17.50\n"
                    + "03/06  ****1111  T-12  Unleaded  12.0  3.50  42.00\n")

    assert _column(records, "activity_quantity") == [50.5, 12]
    assert _column(records, "fuel_type") == ["diesel", "gasoline"]


@pytest.mark.parametrize("product", ["DEF", "Diesel Exhaust Fluid", "AdBlue", "Diesel Exh Fluid", "Urea"])
def test_a_statement_of_only_def_creates_no_record(targets: list[dict], product: str) -> None:
    text = HEADER + COLUMNS + f"03/04  ****1111  T-12  {product}  5.0  3.50  17.50\n03/09  ****1111  T-12  {product}  6.0  3.50  21.00\n"

    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "fuel_type" and c["normalized_value"]]


@pytest.mark.parametrize("text", ["DEF", "Diesel Exhaust Fluid", "AdBlue", "Diesel Exh Fluid", "Blue DEF",
                                  "Car Wash", "Oil change", "Diesel Fuel Filter"])
def test_a_non_fuel_product_is_not_a_fuel(text: str) -> None:
    assert normalize_mobile_fuel(text) is None


@pytest.mark.parametrize("text", ["Diesel", "ULSD", "Defender Diesel", "Unleaded", "Biodiesel B20"])
def test_a_word_that_only_looks_like_a_non_fuel_is_still_a_fuel(text: str) -> None:
    assert normalize_mobile_fuel(text) is not None


# --- 3. the fuel a vehicle log names ----------------------------------------------------------------------------------
def test_a_log_that_names_gasoline_in_its_fuel_column_is_gasoline(targets: list[dict], tmp_path: Path) -> None:
    records = _sheet_read(targets, tmp_path, [
        ["Driver odometer log"], ["Date", "Vehicle", "Odometer", "Fuel", "Gallons"],
        ["2025-03-04", "V-1", 1000, "Unleaded", 12.0], ["2025-03-05", "V-2", 2000, "Regular", 14.0],
        ["2025-03-06", "V-3", 3000, "Premium", 11.0], ["2025-03-07", "V-4", 4000, "E10", 9.0]])

    assert _column(records, "fuel_type") == ["gasoline"] * 4


@pytest.mark.parametrize("header", ["Type of Fuel", "Fuel Product", "Fuel used", "Fuel Name", "Fueltype", "Fuel Purchased", "Product"])
def test_a_log_names_its_fuel_under_any_fuel_header(targets: list[dict], tmp_path: Path, header: str) -> None:
    records = _sheet_read(targets, tmp_path, [
        ["Fleet driver log"], [], ["Date", "Vehicle", "Odometer", header, "Gallons", "Cost"],
        ["2025-03-04", "V-1", 1000, "Unleaded", 12.0, 41.99], ["2025-03-05", "V-2", 2000, "Gasoline", 14.0, 45.99]])

    assert _column(records, "fuel_type") == ["gasoline", "gasoline"]


def test_a_log_text_that_names_gasoline_is_gasoline(targets: list[dict]) -> None:
    for text in ("Gasoline Fleet Log - Q1\nDate  Vehicle  Odometer  Gallons  Miles\n03/04/2025  V-1  1000  12.0  100\n03/05/2025  V-2  2000  14.0  150\n",
                 "Vehicle fuel log\nFuel: Regular Unleaded\nDate  Vehicle  Odometer  Gallons  Cost\n03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n"):
        assert _column(_read(targets, text), "fuel_type") == ["gasoline", "gasoline"]


def test_a_log_that_never_names_a_fuel_is_not_read_as_diesel(targets: list[dict], tmp_path: Path) -> None:
    sheets = [["Driver odometer log"], ["Date", "Driver", "Vehicle", "Odometer", "Gallons"],
              ["2025-03-04", "Lee", "V-1", 1000, 12.0], ["2025-03-05", "Kim", "V-2", 2000, 14.0]]
    outcome = MobileCombustionExtractor().extract(_sheet(tmp_path, sheets), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "fuel_type" and c["normalized_value"]]
    assert _halt(targets, "Driver odometer log\nDate  Vehicle  Odometer  Gallons\n03/04/2025  V-1  1000  12.0\n03/05/2025  V-2  2000  14.0\n") is not None


def test_a_blank_fuel_cell_stays_empty_because_a_fuel_is_never_assumed_from_other_lines(targets: list[dict], tmp_path: Path) -> None:
    records = _sheet_read(targets, tmp_path, [
        ["Date", "Vehicle", "Odometer", "Fuel", "Gallons"],
        ["2025-03-04", "V-1", 1000, "Unleaded", 12.0], ["2025-03-05", "V-2", 2000, None, 14.0]])

    assert _column(records, "fuel_type") == ["gasoline", None]


def test_a_note_about_another_fuel_does_not_turn_a_gasoline_log_to_diesel(targets: list[dict]) -> None:
    text = ("Diesel trucks are on the yard sheet\nVehicle fuel log - sales pickups\nFuel: Gasoline\n"
            "Date  Vehicle  Odometer  Gallons  Cost\n03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n")

    assert _column(_read(targets, text), "fuel_type") == ["gasoline", "gasoline"]


def test_a_table_header_and_a_note_that_name_different_fuels_hold_the_document(targets: list[dict]) -> None:
    text = ("Fleet notes: the diesel box truck is logged on the yard sheet\nVehicle fuel log - sales pickups\n"
            "Date  Vehicle  Odometer  Gasoline (gal)  Cost\n03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n")

    assert _halt(targets, text) == "unsupported_document"


def test_a_header_that_names_two_fuels_holds_the_document(targets: list[dict]) -> None:
    text = ("Vehicle fuel log\nDate  Vehicle  Odometer  Gasoline / Diesel (gal)  Cost\n"
            "03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n")

    assert _halt(targets, text) == "unsupported_document"


def test_a_header_fuel_with_no_other_fuel_named_is_the_tables_fuel(targets: list[dict]) -> None:
    text = ("Vehicle fuel log - sales pickups\nDate  Vehicle  Odometer  Gasoline (gal)  Cost\n"
            "03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n")

    assert _column(_read(targets, text), "fuel_type") == ["gasoline", "gasoline"]


def test_lines_with_a_fuel_of_their_own_are_read_whatever_the_header_says(targets: list[dict]) -> None:
    text = ("Vehicle fuel log\nDate  Vehicle  Fuel  Gasoline (gal)  Odometer\n"
            "03/04/2025  T-12  Diesel  50.5  12000\n03/09/2025  T-13  Diesel  40.0  12500\n")

    assert _column(_read(targets, text), "fuel_type") == ["diesel", "diesel"]


@pytest.mark.parametrize("fuel_line", ["Fuel: No 2 Diesel", "No. 2 Diesel fleet", "Trucks burn No 2 diesel", "Trucks burn No 1 diesel",
                                       "Diesel No 4 fuel oil is not used", "Fuel: Diesel (not E10 gasoline)"])
def test_a_fuel_grade_number_is_not_a_negation(targets: list[dict], fuel_line: str) -> None:
    text = (f"Acme Fleet Vehicle Fuel Log\n{fuel_line}\nDate  Vehicle  Gallons  Odometer\n"
            "03/04/2025  T-12  50.5  12000\n03/09/2025  T-13  40.0  12500\n")

    assert _column(_read(targets, text), "fuel_type") == ["diesel", "diesel"]


@pytest.mark.parametrize("note", ["Gasoline generator excluded", "Gasoline not used", "No gasoline", "Gasoline: n/a"])
def test_a_fuel_ruled_out_after_or_before_its_name_is_not_the_logs_fuel(targets: list[dict], note: str) -> None:
    text = (f"Acme Fleet Vehicle Fuel Log\nTrucks burn No 2 diesel\n{note}\nDate  Vehicle  Gallons  Odometer\n"
            "03/04/2025  T-12  50.5  12000\n03/09/2025  T-13  40.0  12500\n")

    assert _column(_read(targets, text), "fuel_type") == ["diesel", "diesel"]


def test_a_log_whose_only_fuel_is_ruled_out_names_no_fuel(targets: list[dict]) -> None:
    text = ("Acme Fleet Vehicle Fuel Log\nThis log has no diesel\nDate  Vehicle  Gallons  Odometer\n"
            "03/04/2025  T-12  50.5  12000\n03/09/2025  T-13  40.0  12500\n")

    assert _halt(targets, text) is not None


@pytest.mark.parametrize("product", [
    "Diesel Additive", "Diesel Fuel Additive", "Diesel Anti-Gel", "Diesel Fuel Treatment", "Diesel w/ additive", "Diesel + additive",
    "ULSD Treated w/ Anti-Gel", "Unleaded w/ Fuel Treatment", "Premium w/ Techron", "Premium w/ cleaner",
    "Winter Diesel Anti-Gel Blend", "Diesel #2 (Additized)",
])
def test_a_line_naming_a_fuel_and_an_additive_is_held_with_a_note_not_counted(targets: list[dict], product: str) -> None:
    text = (HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
            f"03/05  ****1111  T-12  {product}  1  12.99  12.99\n03/06  ****1111  T-12  Unleaded  12.0  3.50  42.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    records = _records(targets, outcome)

    assert _column(records, "activity_quantity") == [50.5, 12]
    assert any(product[:60] in note and "held" in note for note in outcome.notes)


def test_the_reviewers_additive_line_is_not_one_gallon_of_diesel(targets: list[dict]) -> None:
    text = (HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel Additive  1  12.99  12.99\n"
            "03/06  ****1111  T-12  Unleaded  12.0  3.50  42.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"] == [12.0]
    assert not any(c["field_name"] == "fuel_type" and c["normalized_value"] == "diesel" for c in outcome.candidates)
    assert any("Diesel Additive" in note for note in outcome.notes)


def test_an_additive_a_line_rules_out_does_not_hold_it(targets: list[dict]) -> None:
    records = _read(targets, HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel Clear (no additive)  50.5  3.50  176.75\n"
                    "03/06  ****1111  T-12  Unleaded  12.0  3.50  42.00\n")

    assert _column(records, "activity_quantity") == [50.5, 12]


def test_a_receipt_line_for_a_fuel_additive_is_held_not_read(targets: list[dict]) -> None:
    text = "SHELL\nDate 03/04/2025\nDIESEL ADDITIVE 1.000 GAL @ 12.99\nTotal 12.99\n"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"]]


# --- the review's last probes ------------------------------------------------------------------------------------------
LOG = "Acme Fleet Vehicle Fuel Log March 2025\n"
LOG_LINES = "Date  Vehicle  Gallons  Odometer\n03/04/2025  T-12  50.5  12000\n03/09/2025  T-13  40.0  12500\n"


@pytest.mark.parametrize(("notes", "fuel"), [
    ("Fuel: Unleaded gasoline\nNo 2 trucks were fuelled twice\n", "gasoline"),
    ("Vans run on unleaded\nNo. 2 diesel not used\n", "gasoline"),
    ("#2 diesel not used this month; unleaded only\n", "diesel"),
])
def test_a_count_or_a_grade_beside_a_negation_in_a_log_header(targets: list[dict], notes: str, fuel: str) -> None:
    assert _column(_read(targets, LOG + notes + LOG_LINES), "fuel_type") == [fuel, fuel]


def test_a_short_line_with_odometer_and_amount_both_missing_still_reads_its_quantity(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Odometer  Vehicle  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  T-12  Diesel  50.5  3.50\n03/09  ****1111  T-12  Diesel  40.0  3.50\n")

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 40]


def test_a_line_with_only_a_price_and_an_amount_is_held_not_read_as_a_quantity(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Odometer  Vehicle  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  12000  T-12  Diesel  3.50  176.75\n03/09  ****1111  12500  T-12  Diesel  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"]]


def test_a_name_in_the_vehicle_column_is_held_with_a_note(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Driver  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  J.Smith  Diesel  50.5  3.50  176.75\n03/09  ****1111  A.Ng  Diesel  40.0  3.50  140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"]]
    assert any("J.Smith" in note for note in outcome.notes)


@pytest.mark.parametrize("product", ["Fuel Additive", "Anti-Gel", "Fuel Treatment", "Grease", "Coolant"])
def test_a_product_that_is_only_an_additive_or_part_is_not_fuel(targets: list[dict], product: str) -> None:
    records = _read(targets, HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
                    f"03/06  ****1111  T-12  {product}  2.0  8.00  16.00\n")

    assert _column(records, "activity_quantity") == [50.5]


@pytest.mark.parametrize("note", ["No diesel on this sheet", "Not diesel: these are pickups", "Excluding diesel trucks"])
def test_a_fuel_named_only_to_leave_it_out_is_not_the_logs_fuel(targets: list[dict], note: str) -> None:
    text = (f"{note}\nVehicle fuel log - sales pickups\nDate  Vehicle  Odometer  Unleaded gal  Cost\n"
            "03/04/2025  V-1  1000  12.0  41.99\n03/05/2025  V-2  2000  14.0  45.99\n")

    assert _column(_read(targets, text), "fuel_type") == ["gasoline", "gasoline"]


# --- 4. the exact biodiesel blend ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("product", "pct"), [
    ("B2 Diesel", 2), ("B5 Diesel", 5), ("Diesel B5", 5), ("B5", 5), ("Biodiesel B5", 5),
    ("B10", 10), ("B11 Diesel", 11), ("B20", 20), ("B-5", 5), ("B99", 99),
    ("B99 Biodiesel", 99), ("Diesel B05", 5), ("B7 Diesel", 7),
])
def test_a_blend_is_read_as_its_own_exact_code(targets: list[dict], product: str, pct: int) -> None:
    records = _read(targets, HEADER + COLUMNS + f"03/04  ****1111  T-12  {product}  50.5  3.50  176.75\n"
                    + "03/05  ****1111  T-12  Diesel  40.0  3.50  140.00\n")

    assert records[1]["fuel_type"]["normalized_value"] == f"b{pct}"
    assert records[1]["biofuel_blend_pct"]["normalized_value"] == pct
    assert "biofuel_blend" in records[1]["fuel_type"]["validation_flags"]
    assert records[2]["fuel_type"]["normalized_value"] == "diesel"


def test_b100_is_biodiesel_and_a_plain_diesel_has_no_blend(targets: list[dict]) -> None:
    records = _read(targets, HEADER + COLUMNS + "03/04  ****1111  T-12  B100  50.5  3.50  176.75\n"
                    "03/05  ****1111  T-12  Diesel  40.0  3.50  140.00\n")

    assert _column(records, "fuel_type") == ["biodiesel", "diesel"]
    assert records[1]["biofuel_blend_pct"]["normalized_value"] == 100


def test_b5_is_never_read_as_b20_when_the_document_mentions_b20(targets: list[dict]) -> None:
    text = (HEADER + "Note: trucks V-205 and V-206 are B20 approved\n" + COLUMNS
            + "03/04  ****1111  T-12  B5 Diesel  50.5  3.50  176.75\n03/05  ****1111  T-12  B5  40.0  3.50  140.00\n")
    records = _read(targets, text)

    assert _column(records, "fuel_type") == ["b5", "b5"]
    assert _column(records, "biofuel_blend_pct") == [5, 5]


@pytest.mark.parametrize("text", ["Diesel B5 (approved up to B20)", "Diesel B5 up to B20", "Diesel B5, B20 compatible", "Diesel B5 max B20", "B5 diesel B20 capable"])
def test_a_blend_the_text_only_allows_is_not_the_blend_bought(text: str) -> None:
    hit = normalize_mobile_fuel(text)

    assert hit is not None and hit[:2] == ("diesel", 5)
    assert parse_biofuel_blend(text) == {"blend_pct": 5, "base": "diesel", "bio": "biodiesel"}


@pytest.mark.parametrize("text", ["B5 / B20 diesel", "Diesel B5 B20", "B5 or B20 diesel"])
def test_two_blends_in_one_product_cell_are_read_as_neither(text: str) -> None:
    assert normalize_mobile_fuel(text) is None
    assert parse_biofuel_blend(text) is None


@pytest.mark.parametrize("text", ["Bay B12 diesel", "Pump B-12 Diesel"])
def test_a_bay_or_pump_code_is_not_a_blend(text: str) -> None:
    hit = normalize_mobile_fuel(text)

    assert hit is not None and hit[1] is None


def test_a_blend_column_beside_diesel_makes_the_exact_blend(targets: list[dict], tmp_path: Path) -> None:
    records = _sheet_read(targets, tmp_path, [
        ["Fleet fuel log"], ["Date", "Vehicle", "Odometer", "Fuel", "Blend", "Gallons"],
        ["2025-03-04", "V-1", 1000, "Diesel", "B5", 50.0], ["2025-03-05", "V-2", 2000, "Diesel", "B20", 60.0],
        ["2025-03-06", "V-2", 2000, "Diesel", "5%", 60.0], ["2025-03-07", "V-2", 2000, "Biodiesel", "99%", 60.0],
        ["2025-03-08", "V-2", 2000, "Diesel", None, 60.0], ["2025-03-09", "V-2", 2000, "Biodiesel", "B100", 60.0],
        ["2025-03-10", "V-2", 2000, "Diesel", "B100", 60.0]])

    assert _column(records, "fuel_type") == ["b5", "b20", "b5", "b99", "diesel", "biodiesel", "biodiesel"]
    assert _column(records, "biofuel_blend_pct") == [5, 20, 5, 99, None, 100, 100]


# --- 5. the quantity is never the price or the amount ---------------------------------------------------------------------
@pytest.mark.parametrize("price", ["Price", "Unit Price", "PPU", "Rate", "Price (gal)", "Gallon Price", "Price per Gallon", "$/Gal"])
@pytest.mark.parametrize("order", [0, 1, 2])
def test_the_quantity_is_not_taken_from_a_price_or_amount_column(targets: list[dict], tmp_path: Path, price: str,
                                                                 order: int) -> None:
    tail = [("Gallons", 50.5), (price, 3.51), ("Amount", 177.26)]
    tail = [tail[0], tail[1], tail[2]] if order == 0 else [tail[1], tail[0], tail[2]] if order == 1 else [tail[1], tail[2], tail[0]]
    records = _sheet_read(targets, tmp_path, [
        ["Fleet card statement"], ["Date", "Card", "Vehicle", "Product", *[t[0] for t in tail]],
        ["2025-03-04", "****1111", "T-1", "Diesel", *[t[1] for t in tail]]])

    assert _column(records, "activity_quantity") == [50.5]


def test_a_line_short_of_a_cell_keeps_its_figures_under_their_own_columns(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Odometer  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  T-12  1000  Diesel  50.5  3.50  176.75\n"
            "03/06  ****1111  T-12  Diesel  12.0  3.499  41.99\n")

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 12]


def test_a_line_with_no_quantity_is_not_read_with_its_price(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Odometer  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  T-12  1000  Diesel  50.5  3.50  176.75\n"
            "03/06  ****1111  T-12  1000  Diesel  3.499  41.99\n")
    quantities = _column(_read(targets, text), "activity_quantity")

    assert 3.499 not in quantities and 41.99 not in quantities
    assert quantities[0] == 50.5


def test_a_line_with_a_price_and_an_amount_only_is_not_a_fuel_record(targets: list[dict]) -> None:
    text = (HEADER + COLUMNS + "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n"
            "03/05  ****1111  T-12  Diesel  3.50  97.00\n")
    quantities = _column(_read(targets, text), "activity_quantity")

    assert 3.5 not in quantities and 97 not in quantities


def test_a_driver_named_may_beside_a_small_number_is_not_a_date(targets: list[dict]) -> None:
    text = (HEADER + "Date  Driver  Gallons  Card  Vehicle  Product  Price  Amount\n"
            "03/04  Ann  50.5  ****1111  T-12  Diesel  3.50  176.75\n"
            "03/09  May  12  ****1111  T-13  Diesel  3.50  42.00\n")

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 12]


# --- a statement line short of a cell ----------------------------------------------------------------------------------
ODOMETER = "Date  Card  Odometer  Vehicle  Product  Gallons  Price  Amount\n"


@pytest.mark.parametrize(("lines", "quantities"), [
    (["03/04  ****1111  12000  T-12  Diesel  50.5  3.50", "03/09  ****1111  12500  T-12  Diesel  40.0  3.50"], [50.5, 40]),
    (["03/04  ****1111  12000  T-12  Diesel  50.5  176.75", "03/09  ****1111  12500  T-12  Diesel  40.0  140.00"], [50.5, 40]),
    (["03/04  ****1111  T-12  Diesel  50.5  3.50  176.75", "03/09  ****1111  T-12  Diesel  40.0  3.50  140.00"], [50.5, 40]),
    (["03/04  ****1111  12000  Diesel  50.5  3.50  176.75", "03/09  ****1111  12500  Diesel  40.0  3.50  140.00"], [50.5, 40]),
])
def test_a_line_missing_a_money_or_an_odometer_cell_still_reads_its_quantity(targets: list[dict], lines: list[str],
                                                                             quantities: list[float]) -> None:
    records = _read(targets, HEADER + ODOMETER + "\n".join(lines) + "\n")

    assert _column(records, "activity_quantity") == quantities


def test_a_line_missing_its_amount_reads_its_quantity_with_a_vehicle_in_the_vehicle_column(targets: list[dict]) -> None:
    outcome = MobileCombustionExtractor().extract(
        _text_output(HEADER + ODOMETER + "03/04  ****1111  12000  T-12  Diesel  50.5  3.50\n"), targets, "EV")
    record = _records(targets, outcome)[None]

    assert record["activity_quantity"]["normalized_value"] == 50.5
    assert record["vehicle_or_equipment_id"]["normalized_value"] == "T-12"


@pytest.mark.parametrize("line", [
    "03/04  T-12  J.Smith  Diesel  50.5  3.50  176.75",        # the card is missing: T-12 could be the card or the vehicle
    "03/04  ****1111  J.Smith  Diesel  50.5  3.50  176.75",    # a name is never a vehicle
])
def test_a_driver_name_never_lands_in_the_vehicle_column(targets: list[dict], line: str) -> None:
    text = HEADER + "Date  Card  Vehicle  Driver  Product  Gallons  Price  Amount\n" + line + "\n"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    vehicles = [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "vehicle_or_equipment_id"]

    assert "J.Smith" not in vehicles
    assert not any(c["normalized_value"] == "T-12" and c["field_name"] == "odometer" for c in outcome.candidates)


def test_a_line_that_fits_no_one_way_is_held_with_a_note(targets: list[dict]) -> None:
    text = HEADER + "Date  Card  Vehicle  Driver  Product  Gallons  Price  Amount\n03/04  T-12  J.Smith  Diesel  50.5  3.50  176.75\n"
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"]]
    assert any("J.Smith" in note and "was not read" in note for note in outcome.notes)


def test_with_a_qty_price_total_tax_header_a_line_with_no_quantity_does_not_read_the_price(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Product  Qty  Unit Price  Total  Tax\n"
            "03/04  ****1111  T-12  Diesel  3.50  176.75  12.00\n03/09  ****1111  T-12  Diesel  3.50  140.00  10.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert not [c for c in outcome.candidates if c["field_name"] == "activity_quantity" and c["normalized_value"]]


def test_with_a_qty_price_total_tax_header_a_line_missing_its_tax_reads_its_quantity(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Product  Qty  Unit Price  Total  Tax\n"
            "03/04  ****1111  T-12  Diesel  50.5  3.50  176.75\n03/09  ****1111  T-12  Diesel  40.0  3.50  140.00\n")

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 40]


@pytest.mark.parametrize("first", ["Dec 31", "31-Dec", "12/31"])
def test_a_line_just_over_the_year_end_of_a_january_cycle_is_dated_by_itself(targets: list[dict], first: str) -> None:
    text = ("WEX Fleet Card Statement\nCustomer: Brindle Foods LLC\nBilling period 01/01/2025 - 01/31/2025\n" + COLUMNS
            + f"{first}  ****1111  T-12  Diesel  50.5  3.50  176.75\nJan 05  ****1111  T-12  Diesel  40.0  3.50  140.00\n")
    records = _read(targets, text)

    assert _column(records, "transaction_date") == ["2024-12-31", "2025-01-05"]
    assert not any(PERIOD_FROM_CYCLE in c["validation_flags"] for r in records.values() for c in r.values())


# --- review findings: cycle fallback, subtotals, named dates, held lines, short dates ---------------------------------
DATED_DIESEL = "03/04  ****1111  V-12  Diesel  25.000  3.500  87.50\n03/09  ****1111  V-12  Diesel  30.000  3.500  105.00\n"
UNDATED_COLUMNS = "Card  Vehicle  Product  Gallons  Price  Amount\n"
UNDATED_DIESEL = "****1111  V-12  Diesel  25.000  3.500  87.50\n****1111  V-12  Diesel  30.000  3.500  105.00\n"


@pytest.mark.parametrize("subtotal", [
    "4470  V-12  Diesel  55.000  3.500  192.50",           # a card or vehicle subtotal, unlabelled
    "Diesel  55.000  3.500  192.50",                       # a product total
])
def test_an_unlabelled_subtotal_under_dated_lines_is_never_a_record(targets: list[dict], subtotal: str) -> None:
    records = _read(targets, HEADER + COLUMNS + DATED_DIESEL + subtotal + "\n")

    assert _column(records, "activity_quantity") == [25, 30]
    assert not any(PERIOD_FROM_CYCLE in c["validation_flags"] for r in records.values() for c in r.values())


def test_an_undated_line_that_is_not_a_subtotal_does_not_take_the_cycle_on_a_dated_statement(targets: list[dict]) -> None:
    records = _read(targets, HEADER + COLUMNS + DATED_DIESEL + "****1111  V-12  Diesel  7.000  3.500  24.50\n")

    assert _column(records, "activity_quantity") == [25, 30]


def test_an_undated_line_equal_to_the_dated_lines_above_it_is_a_subtotal(targets: list[dict]) -> None:
    records = _read(targets, HEADER + COLUMNS + DATED_DIESEL + "****1111  V-12  Diesel  55.000  3.500  192.50\n")

    assert _column(records, "activity_quantity") == [25, 30]


def test_a_statement_with_no_dated_line_still_dates_every_line_by_its_cycle(targets: list[dict]) -> None:
    records = _read(targets, HEADER + UNDATED_COLUMNS + UNDATED_DIESEL)

    assert _column(records, "activity_quantity") == [25, 30]
    assert all(PERIOD_FROM_CYCLE in r["transaction_date"]["validation_flags"] for r in records.values())


def test_a_cycle_dated_line_carries_the_cycle_as_its_service_period(targets: list[dict]) -> None:
    records = _read(targets, HEADER + UNDATED_COLUMNS + UNDATED_DIESEL)

    for record in records.values():
        assert record["service_period_start"]["normalized_value"] == "2025-03-01"
        assert record["service_period_end"]["normalized_value"] == "2025-03-31"


def test_a_named_date_keeps_the_rest_of_its_cell() -> None:
    rows = MobileCombustionExtractor()._rows(_text_output(
        HEADER + "04 Mar 4470 V-12 Diesel 25.000 3.500 87.50\n"))

    assert rows[-1].cells[0].text == "2025-03-04 4470 V-12 Diesel 25.000 3.500 87.50"


def test_a_named_date_with_text_after_it_in_its_cell_still_reads_the_line(targets: list[dict]) -> None:
    records = _read(targets, HEADER + "Date  Vehicle  Product  Gallons  Price  Amount\n"
                    "04 Mar 4470  V-12  Diesel  25.000  3.500  87.50\n")

    assert _column(records, "activity_quantity") == [25]
    assert _column(records, "transaction_date") == ["2025-03-04"]
    assert _column(records, "fuel_type") == ["diesel"]


def test_a_line_missing_its_price_is_read_left_to_right_under_a_price_header(targets: list[dict]) -> None:
    text = HEADER + COLUMNS + "03/04  4470  V-12  Diesel  25.000  87.50\n"

    assert _column(_read(targets, text), "activity_quantity") == [25]


def test_a_place_named_like_a_short_date_is_not_redated(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Product  Gallons  Location  Price  Amount\n"
            "03/04  ****1111  V-12  Diesel  25.000  Mar 12  3.500  87.50\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert _column(_records(targets, outcome), "transaction_date") == ["2025-03-04"]
    assert all("2025-03-12" not in str(c["raw_value"]) for c in outcome.candidates)


def test_a_diesel_line_with_a_blend_of_exactly_100_is_biodiesel(targets: list[dict], tmp_path: Path) -> None:
    records = _sheet_read(targets, tmp_path, [
        ["Fleet fuel log"], ["Date", "Vehicle", "Odometer", "Fuel", "Blend", "Gallons"],
        ["2025-03-10", "V-2", 2000, "Diesel", "B100", 60.0], ["2025-03-11", "V-2", 2000, "Diesel", "100%", 60.0]])

    assert _column(records, "fuel_type") == ["biodiesel", "biodiesel"]
    assert _column(records, "biofuel_blend_pct") == [100, 100]


def test_an_undated_line_of_another_vehicle_on_a_dated_statement_is_held_not_counted(targets: list[dict]) -> None:
    text = (HEADER + COLUMNS + "03/04  4470  V-12  Diesel  25.000  3.500  87.50\n"
            "4470  V-14  Diesel  18.000  3.500  63.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    records = _records(targets, outcome)

    assert _column(records, "activity_quantity") == [25]
    assert any("18.000" in note and "not read as a purchase" in note for note in outcome.notes)


def test_a_one_purchase_card_and_its_subtotal_count_once(targets: list[dict]) -> None:
    text = (HEADER + COLUMNS + "03/04  4470  V-12  Diesel  25.000  3.500  87.50\n4470  V-12  Diesel  25.000  3.500  87.50\n"
            "03/09  4471  V-13  Diesel  30.000  3.500  105.00\n4471  V-13  Diesel  30.000  3.500  105.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")

    assert _column(_records(targets, outcome), "activity_quantity") == [25, 30]
    assert sum("Left out a subtotal line" in note for note in outcome.notes) == 2
