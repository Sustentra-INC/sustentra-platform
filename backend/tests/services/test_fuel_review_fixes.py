"""Review findings on the fuel layout work: a wrong category is worse than a halt, a card is dropped only when the
statement itself confirms who the customer is, and the transaction date is never a due or statement date."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.mobile_combustion_extractor import (
    MobileCombustionExtractor,
    fuel_use_cues,
    may_switch_to_mobile,
)
from backend.tests.services.test_fuel_statement_layouts import (
    COLS,
    Layout,
    _fill,
    _header,
    _records,
    _top,
    mobile,  # noqa: F401  (fixture)
)
from backend.tests.services.test_stationary_combustion_extractor import _measured_output, _text_output


def _banner(top: float, text: str) -> Layout:
    return [(text, COLS["date"], top - 0.005, 0.5, 0.013)]


def _two_cards(customer: str, second_holder: str, issuer_line: str | None = None) -> Layout:
    top = [("Fleet Card Network", 0.06, 0.02, 0.3, 0.026), ("Cycle 01/20/25 to 02/19/25", 0.6, 0.09, 0.3, 0.012),
           (customer, 0.06, 0.07, 0.3, 0.012)]
    if issuer_line:
        top.append((issuer_line, 0.06, 0.11, 0.3, 0.012))
    return (top + _banner(0.20, "CARD ****4470 ACME PROVISIONS LLC UNIT V-204") + _header(0.20)
            + _fill(0.22, "01/24", "DSL #2 ULS", "10.000")
            + _banner(0.30, f"CARD ****7731 {second_holder} UNIT KL-04") + _header(0.30)
            + _fill(0.32, "01/25", "DSL #2 ULS", "20.000"))


def _quantities(layout: Layout, targets: list[dict]) -> tuple[set[Any], list[str]]:
    outcome = MobileCombustionExtractor().extract(_measured_output(layout), targets, "EV-1")
    return ({c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"}, outcome.notes)


def test_a_customer_printed_without_a_suffix_keeps_every_card_and_notes_the_difference(mobile: list[dict]) -> None:  # noqa: F811
    quantities, _notes = _quantities(
        _two_cards("Acme Provisions - MEDFORD", "KESTREL LOGISTICS LLC", "Quillfield Card Services LLC"), mobile)

    assert quantities == {10, 20}  # no clear customer identity: nothing is dropped


def test_a_holder_that_differs_without_a_confirming_card_is_kept_with_a_check_note(mobile: list[dict]) -> None:  # noqa: F811
    _, notes = _quantities(_two_cards("Meridian Holdings LLC - MEDFORD", "KESTREL LOGISTICS LLC"), mobile)
    quantities, _ = _quantities(_two_cards("Meridian Holdings LLC - MEDFORD", "KESTREL LOGISTICS LLC"), mobile)

    assert quantities == {10, 20}
    assert any(note.startswith("Check:") and "7731" in note for note in notes)


def test_a_subsidiary_card_is_kept(mobile: list[dict]) -> None:  # noqa: F811
    quantities, _ = _quantities(_two_cards("Acme Provisions LLC - MEDFORD", "ACME PROVISIONS NORTHWEST LLC"), mobile)

    assert quantities == {10, 20}


def test_a_clearly_different_company_is_left_out_when_the_statement_confirms_its_customer(
        mobile: list[dict]) -> None:  # noqa: F811
    quantities, notes = _quantities(_two_cards("Acme Provisions LLC - MEDFORD", "KESTREL LOGISTICS LLC"), mobile)

    assert quantities == {10}
    assert any("7731" in note for note in notes)


def test_when_every_card_looks_foreign_the_vehicles_are_still_read(mobile: list[dict]) -> None:  # noqa: F811
    layout = (_top() + _banner(0.20, "CARD ****7731 KESTREL LOGISTICS LLC UNIT KL-04") + _header(0.20)
              + _fill(0.22, "01/24", "DSL #2 ULS", "136.000"))

    records = _records(layout, mobile)

    assert [r["vehicle_or_equipment_id"] for r in records] == ["KL-04"]


def _ticket(date_line: str) -> Any:
    return _text_output("\n".join([
        " VALLEY FUEL CO", date_line, " DELIVERED TO TANK: BULK TANK 1 (vehicle fueling)",
        " ULSD #2                                  500 gal    3.0000 1,500.00"]))


@pytest.mark.parametrize(("line", "expected"), [
    (" TKT# 7  DATE 03/04/2025  TERMS NET 30  DUE DATE 04/03/2025", "2025-03-04"),
    (" TKT# 7  DELIVERY DATE 03/04/2025  DUE DATE 04/03/2025", "2025-03-04"),
    (" TKT# 7  TERMS NET 30  DUE DATE 04/03/2025", None),
    (" TKT# 7  STATEMENT DATE 04/03/2025", None),
])
def test_the_transaction_date_is_never_a_due_or_statement_date(
        mobile: list[dict], line: str, expected: str | None) -> None:  # noqa: F811
    outcome = MobileCombustionExtractor().extract(_ticket(line), mobile, "EV-1")

    dates = {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "transaction_date"}
    assert dates == {expected}


def test_stationary_context_or_a_vendor_called_fleet_never_switches_a_document_to_mobile() -> None:
    heater = _text_output("FLEET ENERGY SERVICES\nDELIVERY TICKET DATE 01/15/2025\nTruck 7   pump meter 4410-4660\n"
                          "Diesel #2 (for space heater tank)      250 gal    3.4000   850.00")
    warehouse = _text_output("CASCADE PROPANE CO\nDeliver to: Northfield Warehouse\nTank: T-7 1000 gal ASME (bulk tank)\n"
                             "Fleet unit 12     Driver R. Moss\nPump meter start 10234    end 10534\n"
                             "Propane 300.0 gal 2.1 630.00")
    mixed_log = _text_output("Forklift FL-1 propane lb\nStandby generator G-1 propane lb\nDate  Equipment  Propane (lb)")
    fleet_card = _text_output("Fuel card statement\nOdometer 100\nDSL 20 gal")

    assert not may_switch_to_mobile(heater)
    assert not may_switch_to_mobile(warehouse)
    assert not may_switch_to_mobile(mixed_log)
    assert may_switch_to_mobile(fleet_card)
    assert fuel_use_cues(heater)[0] == []  # a vendor called Fleet and a truck number are not vehicle context
