"""Round 2 of the PR 602 review: regressions the round-1 fixes introduced. All data is invented."""

from __future__ import annotations

import pytest

from backend.app.services.stationary_combustion_extractor import (
    _NOT_USAGE_STRONG,
    names_purchased_thermal_product,
    use_of_header,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output
from backend.tests.services.test_stationary_review_602 import ELEC_HEAD, GAS_HEAD, read_elec
from backend.tests.services.test_stationary_table_gaps import _book, read_rows, read_text
from backend.app.services.stationary_combustion_extractor import StationaryCombustionExtractor
from backend.tests.services.test_stationary_table_gaps import TARGETS


def _read_flags(text: str) -> list[tuple[float, list[str]]]:
    outcome = StationaryCombustionExtractor().extract(_text_output(text), TARGETS, "EV-1")
    return [(float(c["normalized_value"]), c.get("validation_flags") or []) for c in outcome.candidates
            if c["field_name"] == "activity_quantity" and c["normalized_value"] is not None]


# --- H1 ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("line", ["Purchased steam - Main St plant", "Chilled water service - Suite 200", "Steam service - Bldg A, 100 Elm Ave",
                                  "Service: Steam (Elm St loop)", "Steam Co. service", "Steam LLC", "Steam usage",
                                  "District heating and steam charge", "Steam Plant Rd steam charge"])
def test_a_street_or_company_word_elsewhere_on_a_steam_line_excuses_nothing(line: str) -> None:
    assert names_purchased_thermal_product(line)
    assert read_text(GAS_HEAD + f"{line}\nUsage 412 therms\n") == []


@pytest.mark.parametrize("line", ["5 Steam Plant Rd, Fresno CA", "Steam Plant Rd", "Downtown District Energy Inc", "ACME Steam Co.",
                                  "Supplier: Downtown District Energy Inc", "Remit to: District Heating LLC"])
def test_a_steam_word_inside_the_name_of_a_street_or_company_is_excused(line: str) -> None:
    assert not names_purchased_thermal_product(line)
    assert [r["quantity"] for r in read_text(GAS_HEAD + f"{line}\nUsage 412 therms\n")] == [41.2]


# --- H2 ---------------------------------------------------------------------------------------------------------------
def test_a_labelled_quantity_with_a_space_group_is_one_number() -> None:
    assert [r["quantity"] for r in read_text("Plant propane delivery\nGallons delivered: 1 186\nProduct: Propane\n")] == [1186.0]
    assert read_elec(_text_output(ELEC_HEAD + "kWh used: 1 250\n")) == [(1.25, "2025-01-05")]
    assert [r["quantity"] for r in read_text(GAS_HEAD + "Usage: 1 250\nUnits: therms\n")] == [125.0]


# --- H3 ---------------------------------------------------------------------------------------------------------------
def test_period_rows_with_space_groups_read_back_whole() -> None:
    text = "Natural gas usage 2025\nJanuary   1 250\nFebruary   1 100\nMarch   900\n"
    assert sorted(r["quantity"] for r in read_text(text)) == [900.0, 1100.0, 1250.0]


def test_a_table_column_with_space_groups_reads_back_whole() -> None:
    got = read_rows([["Month", "Therms"], ["Jan 2025", "1 250"], ["Feb 2025", "1 100"]], title="Valley Gas - Fresno")
    assert sorted(r["quantity"] for r in got) == [110.0, 125.0]


# --- H4 / M1 / M2 -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["Bus garage diesel (gal)", "Fleet yard diesel (gal)", "Truck stop diesel (gal)", "Truck shop diesel (gal)",
                                    "Bus depot diesel (gal)", "Vehicle maintenance shop diesel (gal)"])
def test_a_vehicle_place_is_not_stripped_without_a_heating_word(header: str) -> None:
    assert use_of_header(header) == "mobile"
    assert read_rows([["Month", header], ["Jan 2025", 300], ["Feb 2025", 280]], title="Plant log 2025") == []


@pytest.mark.parametrize("header", ["Fleet propane forklift", "Forklift propane", "Forklift propane cylinders", "Forklift propane (gal)"])
def test_a_forklift_column_without_a_unit_is_never_stationary(header: str) -> None:
    assert read_rows([["Month", header], ["Jan 2025", 300], ["Feb 2025", 280]], title="Plant propane log 2025") == []


def test_a_count_column_for_forklifts_does_not_hold_a_real_fuel_column() -> None:
    got = read_rows([["Month", "Propane delivered (gal)", "Forklift propane cylinders"], ["Jan 2025", 300, 12], ["Feb 2025", 280, 10]],
                    title="Plant propane log 2025")
    assert sorted(r["quantity"] for r in got) == [280.0, 300.0]


@pytest.mark.parametrize("a, b, title", [("Fleet diesel (gal)", "Diesel (gal)", "Plant diesel log 2025"),
                                         ("Forklift propane (gal)", "Total propane (gal)", "Plant propane log 2025")])
def test_a_forklift_or_fleet_fuel_quantity_beside_another_is_still_held(a: str, b: str, title: str) -> None:
    assert read_rows([["Month", a, b], ["Jan 2025", 300, 1200], ["Feb 2025", 280, 1000]], title=title) == []


# --- M3 ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["kWh (Plan 2)", "kWh - Plan A", "Usage (kWh) Plan E-1", "Usage (kWh) (Plan year)", "kWh (Plan E-1)"])
def test_a_tariff_name_after_the_unit_is_usage(header: str) -> None:
    assert not _NOT_USAGE_STRONG.search(header)
    text = ELEC_HEAD + f"Meter   Prior read   Current read   {header}\n1001   45,210   46,460   1,250\n"
    assert read_elec(_text_output(text)) == [(1.25, "2025-01-05")]


@pytest.mark.parametrize("header", ["kWh (plan)", "Gallons - plan", "Usage (budget)", "kWh (forecast)", "Plan kWh"])
def test_a_planning_word_alone_is_not_usage(header: str) -> None:
    assert _NOT_USAGE_STRONG.search(header)


# --- M4 / L1 ----------------------------------------------------------------------------------------------------------
def test_a_stripped_glued_hyphen_is_flagged_for_review() -> None:
    got = _read_flags(GAS_HEAD + "Total usage-1,200 therms\n")
    assert got and got[0][0] == 120.0 and "sign_ambiguous" in got[0][1]


def test_a_bare_unit_label_with_a_glued_hyphen_keeps_the_minus_and_its_flag() -> None:
    got = _read_flags(ELEC_HEAD + "kWh-850\n")
    assert all(v < 0 and "negative_quantity" in f for v, f in got)


@pytest.mark.parametrize("wording", ["Net amount due $120.00", "Credit card payments accepted", "Credit balance $0.00", "Generation charge $12.00"])
def test_unrelated_net_and_credit_words_do_not_count_as_net_metering(wording: str) -> None:
    text = f"Valley Gas Co\nBilling Period: 01/05/2025 - 02/04/2025\n{wording}\nTotal usage-1,200 therms\n"
    got = _read_flags(text)
    assert got and got[0][0] == 120.0


@pytest.mark.parametrize("wording", ["Net metering customer", "Net usage this period", "Exported kWh 1,200", "Solar array installed",
                                     "Generation credit applied", "Received kWh 300"])
def test_real_net_metering_wording_keeps_the_minus(wording: str) -> None:
    text = f"Pacific Valley Power\nAccount Number: 4401-2231-09\nBilling Period: 01/05/2025 - 02/04/2025\n{wording}\nNet kWh-850\n"
    assert [v for v, _ in read_elec(_text_output(text))] == [-0.85]


def test_book_helper_is_importable() -> None:
    assert _book([["a", "b"]])
