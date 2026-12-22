"""Fleet statements priced in other currencies (fictional): the price check holds each price to a limit in the
currency it is printed in, a currency mark on a figure is read as a figure, and no quantity changes or is converted."""

from __future__ import annotations

import pytest

from backend.app.services.extraction_target_service import ExtractionTargetService
from backend.app.services.mobile_combustion_extractor import MobileCombustionExtractor, currency_of
from backend.tests.services.test_fleet_reader_gaps import HEADER, _column, _read
from backend.tests.services.test_stationary_combustion_extractor import _text_output


@pytest.fixture(scope="module")
def targets() -> list[dict]:
    return ExtractionTargetService().get_targets_for_canonical_type("CT-S1-MOBFUEL")


@pytest.mark.parametrize("text,code", [
    ("$3.50", "USD"), ("US$3.50", "USD"), ("USD 3.50", "USD"), ("C$1.85", "CAD"), ("CA$1.85", "CAD"),
    ("CAD 1.85", "CAD"), ("€1.72", "EUR"), ("1.72 EUR", "EUR"), ("£1.45", "GBP"), ("GBP 1.45", "GBP"),
    ("MX$24.50", "MXN"), ("MXN 24.50", "MXN"), ("3.50", "USD"), ("", "USD"),
])
def test_the_currency_a_price_is_printed_in(text: str, code: str) -> None:
    assert currency_of(text) == code


def test_the_header_names_the_currency_when_the_cell_does_not() -> None:
    assert currency_of("24.50", "Price (MXN)") == "MXN"
    assert currency_of("1.85", "Price CAD/L") == "CAD"


@pytest.mark.parametrize("price,amount", [("C$3.50", "C$176.75"), ("CAD 3.50", "CAD 176.75"), ("€3.50", "€176.75"),
                                           ("£3.50", "£176.75"), ("MX$3.50", "MX$176.75")])
def test_a_short_line_keeps_its_quantity_when_prices_carry_a_currency_mark(targets: list[dict], price: str,
                                                                          amount: str) -> None:
    text = (HEADER + "Date  Card  Vehicle  Odometer  Product  Gallons  Price  Amount\n"
            f"03/04  ****1111  T-12  1000  Diesel  50.5  {price}  {amount}\n"
            f"03/06  ****1111  T-12  Diesel  12.0  {price}  C$42.00\n".replace("C$42.00", amount.replace("176.75", "42.00")))

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 12]


def test_a_peso_price_above_the_dollar_limit_is_not_taken_for_an_amount(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Odometer  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  T-12  1000  Diesel  50.5  MX$95.00  MX$4,797.50\n"
            "03/06  ****1111  T-12  Diesel  12.0  MX$95.00  MX$1,140.00\n")

    assert _column(_read(targets, text), "activity_quantity") == [50.5, 12]


def test_a_dollar_price_above_the_limit_still_holds_the_line(targets: list[dict]) -> None:
    text = (HEADER + "Date  Card  Vehicle  Odometer  Product  Gallons  Price  Amount\n"
            "03/04  ****1111  T-12  1000  Diesel  50.5  3.50  176.75\n"
            "03/06  ****1111  T-12  1000  Diesel  12.0  95.00  1,140.00\n")
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV")
    quantities = [c["normalized_value"] for c in outcome.candidates if c["field_name"] == "activity_quantity"]

    assert 95.0 not in [float(q) for q in quantities if q]


@pytest.mark.parametrize("price,amount", [("3.5520", "19,482.72"), ("C$3.5520", "C$19,482.72"), ("CAD 3.5520", "CAD 19,482.72"),
                                           ("$3.5520", "$19,482.72")])
def test_a_delivery_ticket_in_any_of_these_currencies_reads_its_quantity_unchanged(targets: list[dict], price: str,
                                                                                  amount: str) -> None:
    text = "\n".join([
        " SNAKE RIVER ENERGY DISTRIBUTORS",
        " TKT# SR0304-7712     DATE 03/04/2025     TERMINAL Boise Rack",
        " PRODUCT : ULSD #2",
        " DELIVERED TO TANK: BULK TANK 1 (vehicle fueling)",
        f" ULSD #2                                  5,485 gal    {price} {amount}",
        " Fuel delivery fee                            1 ea    50.0000     50.00",
        " TOTAL DUE                                                     19,532.72"])
    outcome = MobileCombustionExtractor().extract(_text_output(text), targets, "EV-1")

    values = {c["field_name"]: c["normalized_value"] for c in outcome.candidates}
    assert values["activity_quantity"] == 5485
