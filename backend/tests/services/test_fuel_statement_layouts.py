"""Layouts of fuel-card statements and fuel delivery tickets found by the blind corpus: lines with no quantity inside a
transaction list, sections per card with a banner printed a hair above each header, dates without a year, day-first
lines under month-first header dates, another company's cards, deliveries loaded in compartments, plain-text tickets."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor
from backend.tests.services.test_stationary_combustion_extractor import _measured_output, _text_output

Layout = list[tuple[str, float, float, float, float]]

COLS = {"date": 0.06, "time": 0.14, "site": 0.20, "odo": 0.44, "product": 0.55, "qty": 0.72, "ppu": 0.80, "amt": 0.90}


@pytest.fixture(scope="module")
def mobile() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


def _line(top: float, cells: dict[str, str]) -> Layout:
    return [(text, COLS[key], top, 0.07, 0.012) for key, text in cells.items()]


def _header(top: float) -> Layout:
    return _line(top, {"date": "Date", "time": "Time", "site": "Site / city", "odo": "Odometer",
                       "product": "Description", "qty": "GAL", "ppu": "PPU", "amt": "Net amt"})


def _fill(top: float, date: str, product: str, qty: str) -> Layout:
    return _line(top, {"date": date, "time": "10:00", "site": "Fuel Stop Medford OR", "odo": "50,000",
                       "product": product, "qty": qty, "ppu": "3.400", "amt": "60.00"})


def _records(layout: Layout, targets: list[dict]) -> list[dict[str, Any]]:
    outcome = MobileCombustionExtractor().extract(_measured_output(layout), targets, "EV-1")
    by_index: dict[Any, dict[str, Any]] = {}
    for candidate in outcome.candidates:
        by_index.setdefault(candidate["record_index"], {})[candidate["field_name"]] = candidate["normalized_value"]
    return list(by_index.values())


def _top(cycle: str = "Cycle 01/20/25 to 02/19/25", due: str = "TOTAL NOW DUE: $100.00 (due 03/13/2025)") -> Layout:
    return [("Fleet Card Network", 0.06, 0.02, 0.3, 0.026), ("MONTHLY FLEET STATEMENT", 0.6, 0.02, 0.3, 0.012),
            ("Acme Provisions LLC - MEDFORD", 0.06, 0.07, 0.3, 0.012), ("Statement date 02/21/2025", 0.6, 0.07, 0.3, 0.012),
            (cycle, 0.6, 0.09, 0.3, 0.012), (due, 0.06, 0.11, 0.4, 0.012)]


def test_a_dated_line_with_no_quantity_inside_the_table_is_skipped_not_the_end_of_it(mobile: list[dict]) -> None:
    layout = _top() + _header(0.20) + _fill(0.22, "01/24/2025", "UNLEADED 87", "10.000") + _line(
        0.24, {"date": "01/24/2025", "time": "10:00", "site": "Fuel Stop Medford OR", "product": "ENGINE OIL 15W-40",
               "amt": "28.49"}) + _fill(0.26, "01/25/2025", "UNLEADED 87", "12.500") + _fill(0.28, "01/26/2025", "DEF", "2.000")

    records = _records(layout, mobile)

    assert [r["activity_quantity"] for r in records] == [10, 12.5]


def test_sections_per_card_with_a_banner_above_each_header_and_year_less_dates(mobile: list[dict]) -> None:
    def banner(top: float, text: str) -> Layout:  # printed a hair above the header: the same visual row
        return [(text, COLS["date"], top - 0.005, 0.5, 0.013)]

    layout = (_top() + banner(0.20, "CARD ****4470 ACME PROVISIONS LLC UNIT V-204 DRIVER H. Lee") + _header(0.20)
              + _fill(0.22, "01/24", "UNLEADED 87", "10.000") + _fill(0.24, "02/11", "UNLEADED 87", "11.000")
              + [("Card ****4470 subtotal", COLS["product"], 0.26, 0.15, 0.012), ("21.000", COLS["qty"], 0.26, 0.06, 0.012)]
              + banner(0.30, "CARD ****4507 ACME PROVISIONS LLC UNIT V-205 DRIVER T. Roe") + _header(0.30)
              + _fill(0.32, "01/23", "B20 BIODIESEL", "36.000") + _fill(0.34, "01/23", "DEF", "1.900")
              + [("PRODUCT SUMMARY", 0.06, 0.40, 0.3, 0.012)])

    records = _records(layout, mobile)

    assert [r["activity_quantity"] for r in records] == [10, 11, 36]
    assert [r["transaction_date"] for r in records] == ["2025-01-24", "2025-02-11", "2025-01-23"]
    assert [r["vehicle_or_equipment_id"] for r in records] == ["V-204", "V-204", "V-205"]
    assert records[2]["fuel_type"] == "b20"  # B20 is not plain diesel: the reviewer chooses the fuel


def test_a_card_held_by_another_company_is_left_out_with_a_note(mobile: list[dict]) -> None:
    def banner(top: float, text: str) -> Layout:
        return [(text, COLS["date"], top - 0.005, 0.5, 0.013)]

    layout = (_top() + banner(0.20, "CARD ****7731 KESTREL LOGISTICS LLC UNIT KL-04 DRIVER B. Ras") + _header(0.20)
              + _fill(0.22, "01/24", "DSL #2 ULS", "136.000")
              + banner(0.30, "CARD ****4248 ACME PROVISIONS LLC UNIT T-105 DRIVER D. Whit") + _header(0.30)
              + _fill(0.32, "01/25", "DSL #2 ULS", "122.000"))

    outcome = MobileCombustionExtractor().extract(_measured_output(layout), mobile, "EV-1")

    quantities = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"}
    assert quantities == {122}
    assert any("7731" in note and "KESTREL" in note for note in outcome.notes)


def test_a_statement_whose_every_card_looks_foreign_is_read_whole(mobile: list[dict]) -> None:
    layout = (_top() + [("CARD ****7731 KESTREL LOGISTICS LLC UNIT KL-04", COLS["date"], 0.195, 0.5, 0.013)]
              + _header(0.20) + _fill(0.22, "01/24", "DSL #2 ULS", "136.000"))

    outcome = MobileCombustionExtractor().extract(_measured_output(layout), mobile, "EV-1")

    assert {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"} == {136}


def test_day_first_lines_are_read_day_first_even_when_the_header_prints_a_month_first_due_date(mobile: list[dict]) -> None:
    layout = (_top(cycle="Period 2025-05-01 to 2025-05-31", due="TOTAL NOW DUE: CAD 100.00 (due 06/28/2025)")
              + _header(0.20) + _fill(0.22, "01/05/25", "DSL #2 ULS", "404.320") + _fill(0.24, "14/05/25", "DSL #2 ULS", "406.640")
              + _fill(0.26, "08/05/25", "DSL #2 ULS", "252.380"))

    records = _records(layout, mobile)

    assert [r["transaction_date"] for r in records] == ["2025-05-01", "2025-05-14", "2025-05-08"]


def test_year_less_dates_without_any_statement_period_are_left_alone(mobile: list[dict]) -> None:
    layout = [("Fleet Card Network", 0.06, 0.02, 0.3, 0.026)] + _header(0.20) + _fill(0.22, "01/24", "UNLEADED 87", "10.000") \
        + _fill(0.24, "01/25", "UNLEADED 87", "11.000")

    records = _records(layout, mobile)

    assert all(r.get("transaction_date") in (None, "") or not str(r["transaction_date"]).startswith("2025") for r in records)


def test_a_delivery_in_compartments_is_one_record_with_the_tables_total(mobile: list[dict]) -> None:
    rows = [("Rainier Petroleum Supply", 0.06, 0.02, 0.3, 0.026), ("BULK DELIVERY TICKET", 0.6, 0.02, 0.3, 0.012),
            ("Delivery date", 0.06, 0.07, 0.1, 0.012), ("February 06, 2025", 0.2, 0.07, 0.2, 0.012),
            ("Delivered to", 0.06, 0.09, 0.1, 0.012), ("Yard Tank 1 (vehicle fueling, 10,000 gal)", 0.2, 0.09, 0.3, 0.012),
            ("Comp.", 0.06, 0.15, 0.05, 0.012), ("Product", 0.2, 0.15, 0.1, 0.012), ("Gross gal", 0.5, 0.15, 0.1, 0.012),
            ("Net gal @ 60F", 0.75, 0.15, 0.1, 0.012),
            ("1", 0.06, 0.17, 0.05, 0.012), ("ULSD #2 Clear", 0.2, 0.17, 0.1, 0.012), ("2,650", 0.5, 0.17, 0.1, 0.012),
            ("2,652", 0.75, 0.17, 0.1, 0.012),
            ("2", 0.06, 0.19, 0.05, 0.012), ("ULSD #2 Clear", 0.2, 0.19, 0.1, 0.012), ("1,900", 0.5, 0.19, 0.1, 0.012),
            ("1,902", 0.75, 0.19, 0.1, 0.012),
            ("TOTAL DELIVERED", 0.06, 0.21, 0.2, 0.012), ("4,550", 0.5, 0.21, 0.1, 0.012), ("4,554", 0.75, 0.21, 0.1, 0.012)]

    records = _records(rows, mobile)

    assert [r["activity_quantity"] for r in records] == [4554]


def test_a_plain_text_ticket_reads_its_billed_fuel_line_and_its_date_not_the_fee(mobile: list[dict]) -> None:
    text = "\n".join([
        " SNAKE RIVER ENERGY DISTRIBUTORS",
        " TKT# SR0304-7712     DATE 03/04/2025     TERMINAL Boise Rack",
        " PRODUCT : ULSD #2",
        " DELIVERED TO TANK: BULK TANK 1 (vehicle fueling)",
        " ULSD #2                                  5,485 gal    3.5520 19,482.72",
        " Fuel delivery fee                            1 ea    50.0000     50.00",
        " TOTAL DUE                                                     $19,532.72"])

    outcome = MobileCombustionExtractor().extract(_text_output(text), mobile, "EV-1")

    values = {c["field_name"]: c["normalized_value"] for c in outcome.candidates}
    assert values["activity_quantity"] == 5485
    assert values["transaction_date"] == "2025-03-04"
    assert values["fuel_type"] == "diesel"


@pytest.mark.parametrize(("headers", "column"), [
    (["date", "hours run", "fuel added after run (gal)", "tank % after"], 2),
    (["date", "run hours", "gallons added", "level after"], 2),
    (["date", "run hours", "tank level after (gal)", "tank level before (gal)"], None),
])
def test_fuel_added_after_a_run_is_the_added_column_a_level_after_is_not(headers: list[str], column: int | None) -> None:
    from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor

    assert StationaryCombustionExtractor._fuel_added_index(headers) == column
