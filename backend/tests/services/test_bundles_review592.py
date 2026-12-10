"""MVP-439, review of #592: the fuel a title names, the electric section, net usage, block names, accounts."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import electricity_extractor as elec
from backend.app.services import stationary_combustion_extractor as gas
from backend.app.services.statement_segments import accounts_of
from backend.tests.services.test_bundles_tier_guard import _charges, _output, _page, _quantities, _read


def _propane(supplier: str, title: str, unit: str = "gal") -> list[dict[str, Any]]:
    return _page(1, [[(supplier, 0.07)], [(title, 0.07)], [("Account number:", 0.07), ("88-1200", 0.3)],
                     [("Delivery date: 01/15/2025", 0.07)],
                     [("Description", 0.07), ("Quantity", 0.4), ("Unit", 0.55), ("Rate", 0.7), ("Amount", 0.85)],
                     [("Product delivered", 0.07), ("500.0", 0.4), (unit, 0.55), ("$2.10", 0.7), ("$1,050.00", 0.85)]])


def _fuels(outcome: Any) -> set[Any]:
    return {c["normalized_value"] for c in outcome.candidates if c["field_name"] == "fuel_type"}


# --- 1. the fuel a title names -----------------------------------------------------------------------------------
@pytest.mark.parametrize("supplier,title", [
    ("Hilltop Propane", "Your Gas Supply Bill"), ("Tri-County Oil & Propane", "Gas Service Bill"),
    ("Hilltop Propane", "Natural Gas Statement")])
def test_a_gas_title_never_makes_gallons_natural_gas(supplier: str, title: str) -> None:
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, _propane(supplier, title))
    assert _fuels(outcome) == {"propane"}


def test_one_pages_title_is_not_applied_to_another_statements_lines() -> None:
    ticket = _page(1, [[("Valley Propane Co.", 0.07)], [("Delivery date: 01/15/2025", 0.07)],
                       [("Gallons delivered: 500 gal", 0.07)]])
    statement = _page(2, [[("Natural Gas Statement", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                          [("Total usage this period: 300 therm", 0.07)]])
    outcome = _read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, ticket + statement)
    assert _fuels(outcome) == {"propane"}


def test_a_natural_gas_title_with_therms_still_names_natural_gas() -> None:
    blocks = _page(1, [[("RIVER BLUFF GAS & PROPANE", 0.07)], [("Natural Gas Statement", 0.07)],
                       [("Total usage this period: 1,200 therm", 0.07)],
                       [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]])
    assert _fuels(_read(gas.StationaryCombustionExtractor(), gas.CANONICAL_TYPE_ID, blocks)) == {"natural_gas"}


# --- 2. the electric reader reads only an electric section ----------------------------------------------------------
def _gas_in_kwh(page: int = 1) -> list[dict[str, Any]]:
    return _page(page, [[("Metro Gas", 0.07), ("NATURAL GAS STATEMENT", 0.6)],
                        [("Service period: Mar 01, 2025 to Mar 31, 2025", 0.07)],
                        [("Total usage this period: 29,300 kWh", 0.07)]])


def test_a_gas_statement_billed_in_kwh_is_not_electricity() -> None:
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _gas_in_kwh())
    assert outcome.halt_reason is not None and _quantities(outcome) == []


def test_in_a_gas_first_mixed_file_the_electric_figure_is_the_electric_record() -> None:
    electric = _page(2, [[("Valley Power and Light", 0.07), ("ELECTRIC SERVICE STATEMENT", 0.6)],
                         [("Service period: Mar 01, 2025 to Mar 31, 2025", 0.07)],
                         [("Total usage this period: 33,556 kWh", 0.07)]])
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _gas_in_kwh() + electric)
    assert outcome.halt_reason is None and _quantities(outcome) == pytest.approx([33.556])


def test_a_gas_section_above_an_electric_one_on_a_page() -> None:
    blocks = _page(1, [[("Valley Utilities", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                       [("NATURAL GAS", 0.07)], [("Total usage this period: 2,930 kWh", 0.07)],
                       [("ELECTRIC", 0.07)], [("Total usage this period: 12,000 kWh", 0.07)]])
    assert _quantities(_read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)) == pytest.approx([12.0])


# --- 6. net usage never over the delivered figure ---------------------------------------------------------------------
def test_the_delivered_figure_wins_over_a_net_usage_line_either_way_round() -> None:
    head = [[("Valley Power and Light", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)]]
    for lines in ([[("kWh used: 12,000", 0.07)], [("Net usage: 9,000 kWh", 0.07)]],
                  [[("Net usage: 9,000 kWh", 0.07)], [("kWh used: 12,000", 0.07)]]):
        outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, _page(1, [*head, *lines]))
        assert _quantities(outcome) == pytest.approx([12.0])
        assert not any("net_of_generation_quantity" in c["validation_flags"] for c in outcome.candidates)


def test_a_net_only_bill_is_read_and_flagged() -> None:
    blocks = _page(1, [[("Valley Power and Light", 0.07)], [("Service period: Jan 01, 2025 to Jan 31, 2025", 0.07)],
                       [("Net usage: 9,000 kWh", 0.07)]])
    outcome = _read(elec.ElectricityExtractor(), elec.CANONICAL_TYPE_ID, blocks)
    assert _quantities(outcome) == pytest.approx([9.0])
    quantity = next(c for c in outcome.candidates if c["field_name"] == "activity_quantity")
    assert "net_of_generation_quantity" in quantity["validation_flags"]


# --- 3. block names ------------------------------------------------------------------------------------------------
def test_a_summer_block_is_one_block_whatever_follows_the_word() -> None:
    assert _charges(("Natural gas delivery - summer", "3,811", "therms"),
                    ("Natural gas supply - summer rate", "3,811", "therms")) == [3811.0]


def test_the_quantity_is_not_part_of_the_block_name() -> None:
    # "summer" + "3,811" must not read as the block "summer 3"
    assert _charges(("Natural gas delivery - summer", "3", "therms"),
                    ("Natural gas supply - summer", "3", "therms")) == [3.0]


def test_tier_names_keep_their_whole_number() -> None:
    assert _charges(("First 1,000 therms", "1,000", "therms"), ("Next 1,000 therms", "1,000", "therms"),
                    ("Next 1,500 therms", "1,000", "therms")) == [1000.0, 1000.0, 1000.0]


# --- 5. the value under an account heading ----------------------------------------------------------------------------
def test_a_value_under_an_account_heading_must_look_like_an_account() -> None:
    def accounts(value: str) -> set[str]:
        rows = gas.StationaryCombustionExtractor()._rows(_output(_page(1, [
            [("ACCOUNT NUMBER", 0.07), ("REMIT TO", 0.5)], [(value, 0.07), ("x", 0.5)]])))
        return accounts_of(rows)

    assert accounts("31-770912") == {"31-770912"}
    assert accounts("PO Box 4410, Madison WI") == set()
    assert accounts("Invoice 7091225010") == set()
    assert accounts("Remit address") == set()
