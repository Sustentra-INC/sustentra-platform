"""MVP-438: fleet fuel statement follow-ups (fictional statements).

A dated daily subtotal is not a purchase, an undated line under a total line is never dropped without a trace, notes
and remarks beside per-line vehicle evidence do not make a fleet card statement stationary, and a periodic fuel log
keeps its facility column and its month or period."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest

from backend.app.adapters.parsers.excel_parser import ExcelParser
from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import (
    MobileCombustionExtractor,
    has_stationary_signal,
    may_switch_to_mobile,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output

HEAD = ["Date", "Card", "Vehicle", "Odometer", "Merchant", "Product", "Gallons", "Amount"]
TOP = [["WEX Fleet Card Statement"], ["Customer: Brindle Foods LLC"], ["Statement period 03/01/2025 - 03/31/2025"]]
A = ["03/31/25", 1111, "T-12", 50210, "Pilot Reno", "Diesel", 200.1, 700.35]
B = ["03/31/25", 2222, "T-14", 40100, "Loves Sparks", "Diesel", 210.1, 735.35]
NEXT = ["04/01/25", 1111, "T-12", 50500, "Pilot Reno", "Diesel", 90.0, 315.0]
BLANK: list[Any] = [None] * 8


def _line(**cells: Any) -> list[Any]:
    out = list(BLANK)
    for name, value in cells.items():
        out[HEAD.index(name)] = value
    return out


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


def _parsed(tmp_path: Path, rows: list[list[Any]], top: list[list[Any]] = TOP, head: list[str] | None = None) -> dict:
    path = tmp_path / "statement.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for line in top:
        sheet.append(line)
    sheet.append(head or HEAD)
    for line in rows:
        sheet.append(line)
    workbook.save(path)
    return ExcelParser().parse(path, "D", "R")


def _read(targets: list[dict], parsed: dict) -> tuple[dict[int | None, dict[str, Any]], list[str]]:
    outcome = MobileCombustionExtractor().extract(parsed, targets, "EV")
    assert outcome.halt_reason is None
    records: dict[int | None, dict[str, Any]] = {}
    for c in outcome.candidates:
        records.setdefault(c["record_index"], {})[c["field_name"]] = c
    return records, outcome.notes


def _quantities(records: dict[int | None, dict[str, Any]]) -> list[float]:
    return [r["activity_quantity"]["normalized_value"] for _, r in sorted(records.items(), key=lambda kv: kv[0] or 0)]


# --- 1. daily subtotals ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("subtotal", [
    _line(Date="03/31/25", Merchant="Daily total", Gallons=410.2, Amount=1435.7),
    _line(Date="03/31/25 Daily total", Gallons=410.2, Amount=1435.7),
    _line(Date="03/31/25", Merchant="Total for date", Gallons=410.2, Amount=1435.7),
    _line(Date="03/31/25", Merchant="DAY TOTAL:", Gallons=410.2),
    _line(Date="03/31/25", Merchant="Daily sub total", Gallons=410.2),
    _line(Date="03/31/25", Merchant="Subtotal", Gallons=410.2),
    _line(Date="03/31/25", Merchant="Weekly subtotal", Gallons=999.9, Amount=3000.0),  # label alone: no sum to match
    _line(Date="03/31/25", Gallons=410.2, Amount=1435.7),  # no label: the sum of the day's lines, no vehicle or card
])
def test_a_dated_subtotal_row_is_not_a_transaction(targets: list[dict], tmp_path: Path, subtotal: list[Any]) -> None:
    records, notes = _read(targets, _parsed(tmp_path, [A, B, subtotal, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]
    assert any(note.startswith("Left out a subtotal line") for note in notes)


def test_a_subtotal_row_above_its_lines_is_not_a_transaction(targets: list[dict], tmp_path: Path) -> None:
    records, _ = _read(targets, _parsed(tmp_path, [_line(Date="03/31/25", Gallons=410.2), A, B, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]


def test_a_subtotal_row_in_the_product_column_is_not_a_transaction(targets: list[dict], tmp_path: Path) -> None:
    records, _ = _read(targets, _parsed(tmp_path, [A, B, _line(Date="03/31/25", Product="Daily total", Gallons=410.2), NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]


@pytest.mark.parametrize("purchase", [
    ["03/31/25", 3333, "T-20", 30000, "Shell", "Diesel", 410.2, 1435.7],  # equals the day's sum, names its own vehicle and card
    ["03/31/25", 3333, "T-20", 30000, "Total", "Diesel", 100.0, 350.0],  # a station called Total
    ["03/31/25", 3333, "T-20", 30000, "Total on Main St", "Diesel", 100.0, 350.0],
    ["03/31/25", 3333, "T-20", 30000, "Daytona Fuel", "Diesel", 100.0, 350.0],
])
def test_a_real_purchase_is_never_taken_for_a_subtotal(targets: list[dict], tmp_path: Path, purchase: list[Any]) -> None:
    records, notes = _read(targets, _parsed(tmp_path, [A, B, purchase, NEXT]))

    assert _quantities(records) == [200.1, 210.1, purchase[6], 90]
    assert not any("subtotal" in note for note in notes)


def test_two_equal_fills_and_their_sum_with_a_vehicle_each_are_all_purchases(targets: list[dict], tmp_path: Path) -> None:
    rows = [["03/31/25", 1, "T-1", 1000, "Pilot", "Diesel", 100.0, 1.0], ["03/31/25", 2, "T-2", 2000, "Pilot", "Diesel", 100.0, 1.0],
            ["03/31/25", 3, "T-3", 3000, "Pilot", "Diesel", 200.0, 1.0]]

    records, _ = _read(targets, _parsed(tmp_path, rows))

    assert _quantities(records) == [100, 100, 200]


def test_a_subtotal_never_hides_another_day(targets: list[dict], tmp_path: Path) -> None:
    """The sum is judged inside one date's own run: a line of another date between them breaks the run."""

    other_day = ["04/02/25", 5555, "T-30", 1, "Shell", "Diesel", 5.0, 1.0]
    records, _ = _read(targets, _parsed(tmp_path, [A, other_day, B, _line(Date="03/31/25", Gallons=410.2)]))

    assert _quantities(records) == [200.1, 5, 210.1, 410.2]


# --- 2. an undated line under a total line ---------------------------------------------------------------------
def test_an_undated_line_after_a_skipped_total_is_flagged_not_dropped(targets: list[dict], tmp_path: Path) -> None:
    records, notes = _read(targets, _parsed(tmp_path, [
        A, B, _line(Product="Daily total", Gallons=410.2), _line(Product="Diesel", Gallons=15.0, Amount=52.5), NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]
    assert "undated_line_not_read" in records[2]["activity_quantity"]["validation_flags"]
    assert not any("undated_line_not_read" in r["activity_quantity"]["validation_flags"] for i, r in records.items() if i != 2)
    assert any("undated line" in note and "Diesel 15" in note for note in notes)


def test_an_undated_line_after_a_labelled_total_first_column_is_flagged(targets: list[dict], tmp_path: Path) -> None:
    records, _ = _read(targets, _parsed(tmp_path, [
        A, B, _line(Date="Total", Gallons=410.2), _line(Product="Diesel", Gallons=15.0), NEXT]))

    assert "undated_line_not_read" in records[2]["activity_quantity"]["validation_flags"]


@pytest.mark.parametrize("line", [
    _line(Merchant="RENO NV"),  # wrapped text, no quantity
    _line(Product="Motor oil", Gallons=2.0, Amount=12.5),  # not a fuel
])
def test_an_undated_line_that_holds_no_fuel_quantity_is_not_flagged(targets: list[dict], tmp_path: Path,
                                                                    line: list[Any]) -> None:
    records, notes = _read(targets, _parsed(tmp_path, [A, B, _line(Product="Daily total", Gallons=410.2), line, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]
    assert not any("undated_line_not_read" in r["activity_quantity"]["validation_flags"] for r in records.values())
    assert not any("undated line" in note for note in notes)


def test_a_statement_with_no_total_line_has_nothing_to_flag(targets: list[dict], tmp_path: Path) -> None:
    records, notes = _read(targets, _parsed(tmp_path, [A, B, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]
    assert notes == []


# --- 3. notes and remarks --------------------------------------------------------------------------------------
def _card_statement(tmp_path: Path, *top_lines: str) -> dict:
    return _parsed(tmp_path, [A, B, NEXT], top=[["WEX Fleet Card Statement"], ["Customer: Brindle Foods LLC"],
                                                *[[line] for line in top_lines], ["Statement period 03/01/2025 - 03/31/2025"]])


@pytest.mark.parametrize("line", [
    "Remarks: card limits under review; process questions to fleet desk",
    "Notes: process lines reviewed quarterly",
    "Comments: the drivers' block heaters are plugged in overnight",
    "Notes: winter-blend diesel keeps trucks running in the cold",
    "REMARKS: heating allowance paid to drivers",
])
def test_a_note_beside_vehicle_lines_does_not_hold_a_fleet_card_statement(tmp_path: Path, line: str) -> None:
    parsed = _card_statement(tmp_path, line)

    assert not has_stationary_signal(parsed)
    assert may_switch_to_mobile(parsed)


def test_a_plain_line_about_block_heaters_is_not_a_fuel_burner(tmp_path: Path) -> None:
    assert not has_stationary_signal(_card_statement(tmp_path, "Trucks parked overnight use block heaters"))


@pytest.mark.parametrize("line", [
    "Deliver to: Plant 4 oven burner",
    "Delivered to: boiler room",
    "Use: process heating",
    "Equipment: standby generator",
    "Instructions: fill the boiler day tank",
    "Account: 4471 Springfield Plant boiler house",
    "Space heater in the shop",
])
def test_equipment_in_a_delivery_or_use_line_still_holds_the_statement(tmp_path: Path, line: str) -> None:
    assert has_stationary_signal(_card_statement(tmp_path, line))


def test_a_note_with_no_vehicle_evidence_is_still_read_as_use() -> None:
    delivery = _text_output("VALLEY FUEL CO\nDELIVERY DATE 03/04/2025\nNotes: process dryers on the plant floor\n"
                            "ULSD #2      500 gal    3.0000   1,500.00")

    assert has_stationary_signal(delivery)
    assert not may_switch_to_mobile(delivery)


def test_a_delivery_line_still_holds_when_a_note_sits_beside_it(tmp_path: Path) -> None:
    parsed = _card_statement(tmp_path, "Remarks: process questions to fleet desk", "Deliver to: boiler room")

    assert has_stationary_signal(parsed)


# --- 4. a periodic fuel log: facility column, month or period ---------------------------------------------------
LOG_HEAD = ["month", "facility", "propane_gallons", "use"]


def _log(tmp_path: Path, rows: list[list[Any]], head: list[str] = LOG_HEAD) -> dict:
    return _parsed(tmp_path, rows, top=[], head=head)


def test_a_forklift_propane_log_keeps_its_facility_and_its_months(targets: list[dict], tmp_path: Path) -> None:
    rows = [["2025-01", "Halvorsen Fresno DC", 612, "Forklift cylinders (LPG)"],
            ["2025-02", "Halvorsen Fresno DC", 588, "Forklift cylinders (LPG)"],
            ["2025-03", "Halvorsen Boise Depot", 640, "Forklift cylinders (LPG)"]]

    records, _ = _read(targets, _log(tmp_path, rows))

    assert [(r["facility_name"]["normalized_value"], r["service_period_start"]["normalized_value"],
             r["service_period_end"]["normalized_value"]) for _, r in sorted(records.items())] == [
        ("Halvorsen Fresno DC", "2025-01-01", "2025-01-31"), ("Halvorsen Fresno DC", "2025-02-01", "2025-02-28"),
        ("Halvorsen Boise Depot", "2025-03-01", "2025-03-31")]
    assert _quantities(records) == [612, 588, 640]
    assert records[1]["transaction_date"]["normalized_value"] == "2025-01-01"  # the mobile calculation counts by it


def test_a_log_with_no_facility_column_or_no_month_gets_neither_field(targets: list[dict], tmp_path: Path) -> None:
    rows = [["2025-01", 612, "Forklift cylinders (LPG)"], ["2025-02", 588, "Forklift cylinders (LPG)"]]
    records, _ = _read(targets, _log(tmp_path, rows, ["month", "propane_gallons", "use"]))
    assert all("facility_name" not in r for r in records.values())

    dated = [["03/05/2025", "Halvorsen Fresno DC", 612, "Forklift cylinders (LPG)"],
             ["03/12/2025", "Halvorsen Fresno DC", 588, "Forklift cylinders (LPG)"]]
    records, _ = _read(targets, _log(tmp_path, dated, ["date", "facility", "propane_gallons", "use"]))
    assert all("service_period_start" not in r and "service_period_end" not in r for r in records.values())
    assert [r["facility_name"]["normalized_value"] for r in records.values()] == ["Halvorsen Fresno DC"] * 2


def test_a_fleet_log_by_vehicle_never_reads_its_home_base_as_the_facility(targets: list[dict], tmp_path: Path) -> None:
    head = ["Date", "Vehicle", "Facility", "Product", "Gallons"]
    rows = [["03/31/25", "T-12", "Plant 3", "Diesel", 200.1], ["03/31/25", "T-14", "Plant 3", "Diesel", 210.1]]

    records, _ = _read(targets, _parsed(tmp_path, rows, head=head))

    assert all("facility_name" not in r for r in records.values())
    assert _quantities(records) == [200.1, 210.1]


def test_a_card_statement_never_reads_a_facility_from_a_facility_column(targets: list[dict], tmp_path: Path) -> None:
    head = ["Date", "Card", "Vehicle", "Facility", "Product", "Gallons"]
    rows = [["03/31/25", 1111, "T-12", "Plant 3", "Diesel", 200.1], ["03/31/25", 2222, "T-14", "Plant 3", "Diesel", 210.1]]

    records, _ = _read(targets, _parsed(tmp_path, rows, head=head))

    assert all("facility_name" not in r for r in records.values())


# --- review of #593 ------------------------------------------------------------------------------------------------
def _top(*lines: str) -> list[list[Any]]:
    return [[line] for line in lines]


def test_equipment_in_a_note_still_holds_a_log_that_shows_an_odometer(tmp_path: Path) -> None:
    rows = [["03/05/25", "GEN-1", 0, "Diesel", 50.0], ["03/12/25", "GEN-2", 0, "Diesel", 60.0],
            ["03/19/25", "GEN-1", 0, "Diesel", 55.0]]
    parsed = _parsed(tmp_path, rows, top=_top("Fuel log", "Notes: units GEN-1 and GEN-2 are the standby generators at the Reno plant"),
                     head=["Date", "Unit", "Odometer", "Product", "Gallons"])
    assert has_stationary_signal(parsed)
    assert not may_switch_to_mobile(parsed)

    rows = [["03/05/25", "TRK-9", 100, "Propane", 50.0], ["03/12/25", "TRK-9", 180, "Propane", 60.0]]
    parsed = _parsed(tmp_path, rows, top=_top("Propane deliveries", "Comments: propane for the warehouse space heaters"),
                     head=["Date", "Truck", "Odometer", "Product", "Gallons"])
    assert has_stationary_signal(parsed)


@pytest.mark.parametrize("merchant", ["Total for Less Fuel", "Total by Pilot", "Total for Pilot #4"])
def test_a_purchase_whose_merchant_reads_total_for_keeps_its_own_vehicle_and_card(
        targets: list[dict], tmp_path: Path, merchant: str) -> None:
    purchase = ["03/31/25", 3333, "T-20", 30000, merchant, "Diesel", 100.0, 350.0]
    records, _ = _read(targets, _parsed(tmp_path, [A, B, purchase, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 100, 90]


@pytest.mark.parametrize("quantities", [[10, 20, 30], [30, 10, 20], [20, 30, 10]])
def test_with_no_identity_column_a_fill_that_equals_a_sum_is_kept(
        targets: list[dict], tmp_path: Path, quantities: list[float]) -> None:
    rows = [["03/31/25", "Diesel", q] for q in quantities]
    records, notes = _read(targets, _parsed(tmp_path, rows, head=["Date", "Product", "Gallons"]))

    assert _quantities(records) == quantities
    assert not any("subtotal" in n for n in notes)


def test_with_no_identity_column_a_quantity_only_row_is_a_subtotal(targets: list[dict], tmp_path: Path) -> None:
    rows = [["03/31/25", "Diesel", 10], ["03/31/25", "Diesel", 20], ["03/31/25", None, 30]]
    records, _ = _read(targets, _parsed(tmp_path, rows, head=["Date", "Product", "Gallons"]))

    assert _quantities(records) == [10, 20]


@pytest.mark.parametrize("label", ["Week ending 03/28 total", "Week 13 total", "Monthly total", "Card total",
                                   "Card 4470 total", "****4470 Total", "Daily Sub-Total", "Week of 03/24 subtotal"])
@pytest.mark.parametrize("repeats", [False, True])
def test_more_subtotal_labels_are_dropped_even_when_they_repeat_the_vehicle_and_card(
        targets: list[dict], tmp_path: Path, label: str, repeats: bool) -> None:
    line = ["03/31/25", 1111 if repeats else None, "T-12" if repeats else None, None, label, None, 410.2, 1435.7]
    records, notes = _read(targets, _parsed(tmp_path, [A, B, line, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]
    assert any(n.startswith("Left out a subtotal line") for n in notes)


def test_a_card_number_cell_followed_by_a_total_cell_is_a_subtotal(targets: list[dict], tmp_path: Path) -> None:
    line = _line(Date="03/31/25", Card=4470, Merchant="Total", Gallons=410.2)
    records, _ = _read(targets, _parsed(tmp_path, [A, B, line, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 90]


def test_the_facility_is_decided_per_table_not_per_row(targets: list[dict], tmp_path: Path) -> None:
    head = ["Date", "Vehicle", "Facility", "Product", "Gallons"]
    rows = [["03/31/25", "T-12", "Plant 3", "Diesel", 200.1], ["03/31/25", None, "Plant 3", "Diesel", 210.1]]
    records, _ = _read(targets, _parsed(tmp_path, rows, head=head))

    assert all("facility_name" not in r for r in records.values())


@pytest.mark.parametrize("header", ["Facility (supplier)", "Facility of supplier", "Ship from"])
def test_a_header_that_only_starts_with_facility_is_not_a_facility(
        targets: list[dict], tmp_path: Path, header: str) -> None:
    rows = [["2025-01", "Acme Propane", 612], ["2025-02", "Acme Propane", 588]]
    records, _ = _read(targets, _parsed(tmp_path, rows, top=[], head=["month", header, "propane_gallons"]))

    assert all("facility_name" not in r for r in records.values())


def test_a_period_that_crosses_a_month_is_not_a_service_period(targets: list[dict], tmp_path: Path) -> None:
    rows = [["03/20/2025 - 04/10/2025", "Halvorsen Fresno DC", 612, "Forklift propane"], ["04/11/2025 - 04/28/2025", "Halvorsen Fresno DC", 588, "Forklift propane"]]
    records, _ = _read(targets, _parsed(tmp_path, rows, top=[], head=["period", "facility", "propane_gallons", "use"]))

    assert "service_period_start" not in records[1]
    assert records[2]["service_period_start"]["normalized_value"] == "2025-04-11"


def test_a_station_called_total_with_a_card_and_no_sum_is_a_purchase(targets: list[dict], tmp_path: Path) -> None:
    line = _line(Date="03/31/25", Card=4470, Merchant="Total", Gallons=55.5)
    records, _ = _read(targets, _parsed(tmp_path, [A, B, line, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 55.5, 90]


@pytest.mark.parametrize("merchant", ["76 Total", "Card 4470 Total", "7-Eleven 12 Total"])
def test_a_purchase_whose_merchant_is_a_number_and_total_keeps_its_card_and_vehicle(
        targets: list[dict], tmp_path: Path, merchant: str) -> None:
    purchase = ["03/31/25", 3333, "T-20", 30000, merchant, "Diesel", 100.0, 350.0]
    records, _ = _read(targets, _parsed(tmp_path, [A, B, purchase, NEXT]))

    assert _quantities(records) == [200.1, 210.1, 100, 90]
