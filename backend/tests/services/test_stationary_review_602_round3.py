"""Round 3 of the PR 602 review: the last known gaps. All data is invented."""

from __future__ import annotations

import pytest

from backend.app.services.stationary_combustion_extractor import (
    _NET_WORDING_RE,
    _NOT_USAGE_STRONG,
    StationaryCombustionExtractor,
    names_purchased_thermal_product,
)
from backend.tests.services.test_stationary_combustion_extractor import _text_output
from backend.tests.services.test_stationary_review_602 import ELEC_HEAD, GAS_HEAD
from backend.tests.services.test_stationary_table_gaps import TARGETS, _book, read_rows, read_text


def _outcome(doc):
    return StationaryCombustionExtractor().extract(doc, TARGETS, "EV-1")


# --- 1. the mobile-column hold looks at the header row of a table only -------------------------------------------------
def test_a_forklift_line_of_text_on_a_ticket_does_not_hold_the_gallons() -> None:
    text = "Plant propane delivery\nProduct: Propane\nGallons delivered: 312.5\nForklift propane   Call today\n"
    assert [r["quantity"] for r in read_text(text)] == [312.5]


def test_a_note_row_under_a_sheet_does_not_hold_it() -> None:
    got = read_rows([["Month", "Propane (gal)"], ["Jan 2025", 300], ["Feb 2025", 280], ["Notes", "Forklift propane billed separately"]],
                    title="Plant propane log 2025")
    assert sorted(r["quantity"] for r in got) == [280.0, 300.0]


def test_a_real_hold_gives_the_reviewer_a_reason() -> None:
    out = _outcome(_book([["Month", "Forklift propane", "Propane (gal)"], ["Jan 2025", 300, 1000], ["Feb 2025", 280, 920]],
                         title="Plant propane log 2025"))
    assert out.halt_reason is not None and "forklift" in out.halt_reason["message"].lower()
    out = _outcome(_book([["Month", "Forklift propane"], ["Jan 2025", 300], ["Feb 2025", 280]], title="Plant propane log 2025"))
    assert out.halt_reason is not None and out.halt_reason["code"] == "unsupported_document"


# --- 2. a count excuses a column only when it is evidently a count ------------------------------------------------------
@pytest.mark.parametrize("rows, title", [
    ([["Month", "Forklift propane hours", "Propane (gal)"], ["Jan 2025", 160, 300], ["Feb 2025", 150, 280]], "Plant propane log 2025"),
    ([["Month", "Truck diesel trips", "Diesel (gal)"], ["Jan 2025", 22, 1200], ["Feb 2025", 20, 1000]], "Plant diesel log 2025"),
    ([["Month", "Forklift propane tank fills (gal)", "Propane delivered (gal)"], ["Jan 2025", 40, 300], ["Feb 2025", 30, 280]],
     "Plant propane log 2025"),
    ([["Month", "Fleet diesel miles", "Diesel (gal)"], ["Jan 2025", 9000, 1200], ["Feb 2025", 8000, 1000]], "Plant diesel log 2025"),
])
def test_a_forklift_or_fleet_column_that_may_be_fuel_still_holds(rows, title) -> None:
    assert read_rows(rows, title=title) == []


@pytest.mark.parametrize("header", ["Forklift propane cylinders", "Forklift propane bottles", "Forklift propane cylinder exchanges"])
def test_a_cylinder_count_is_excused(header: str) -> None:
    got = read_rows([["Month", "Propane delivered (gal)", header], ["Jan 2025", 300, 12], ["Feb 2025", 280, 10]], title="Plant propane log 2025")
    assert sorted(r["quantity"] for r in got) == [280.0, 300.0]


# --- 3. a planned figure is not a tariff -----------------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["kWh plan vs actual", "kWh (plan estimate)", "kWh plan est.", "kWh plan budget", "kWh plan forecast",
                                    "kWh plan target"])
def test_plan_followed_by_a_planning_word_is_planning(header: str) -> None:
    assert _NOT_USAGE_STRONG.search(header)


@pytest.mark.parametrize("header", ["kWh (Plan E-1)", "kWh - Plan A", "kWh (Plan 2)", "Usage (kWh) Plan TOU-D", "kWh (Plan year)"])
def test_plan_followed_by_a_tariff_code_or_year_is_a_tariff(header: str) -> None:
    assert not _NOT_USAGE_STRONG.search(header)


# --- 4. days and usage in one cell ------------------------------------------------------------------------------------------
def test_a_days_column_cell_is_never_a_quantity() -> None:
    got = read_rows([["Month", "Days", "Therms"], ["Jan 2025", "30 450", None], ["Feb 2025", "28 400", None]], title="Valley Gas - Fresno")
    assert all(r["quantity"] not in (3045.0, 30450.0, 304.5) and r["quantity"] < 300 for r in got)  # none of 30,450 therms (3,045 MMBtu)


def test_unheaded_period_rows_do_not_merge_a_days_and_usage_cell() -> None:
    text = "Valley Gas Co\nBilling Period: 01/05/2025 - 02/04/2025\nJanuary   30 450\nFebruary   28 400\n"
    assert all(r["quantity"] < 300 for r in read_text(text))


def test_a_usage_header_over_period_rows_still_merges() -> None:
    text = "Natural gas usage 2025\nJanuary   1 250\nFebruary   1 100\nMarch   900\n"
    assert sorted(r["quantity"] for r in read_text(text)) == [900.0, 1100.0, 1250.0]


def test_a_labelled_days_like_number_is_held() -> None:
    text = GAS_HEAD + "Usage: 30 450\nUnits: therms\n"
    assert all(r["quantity"] < 300 for r in read_text(text))
    out = _outcome(_text_output(text))
    assert out.halt_reason is not None and "days" in out.halt_reason["message"]


def test_a_quantity_header_without_a_days_word_still_merges_30_450() -> None:
    got = read_rows([["Month", "Therms"], ["Jan 2025", "30 450"], ["Feb 2025", "28 400"]], title="Valley Gas - Fresno")
    assert sorted(r["quantity"] for r in got) == [2840.0, 3045.0]


def test_a_days_word_on_the_table_holds_a_days_like_cell() -> None:
    got = read_rows([["Month", "Days", "Usage Therms"], ["Jan 2025", 31, "30 450"], ["Feb 2025", 28, "28 400"]], title="Valley Gas - Fresno")
    assert got == []


# --- 5. a party line is excused only by a company suffix or a street word -----------------------------------------------------
@pytest.mark.parametrize("line", ["Supplier: Steam", "Company: Steam", "Remit to: Downtown Steam", "Supplier: District Energy"])
def test_a_party_line_without_a_company_suffix_halts(line: str) -> None:
    assert names_purchased_thermal_product(line)
    assert read_text(GAS_HEAD + f"{line}\nUsage 412 therms\n") == []


@pytest.mark.parametrize("line", ["Supplier: Downtown Steam LLC", "Remit to: Downtown District Energy Inc", "Company: Steam Plant Rd Co"])
def test_a_party_line_with_a_company_suffix_is_excused(line: str) -> None:
    assert not names_purchased_thermal_product(line)


# --- 6. net wording -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("wording", ["Returned energy", "Energy sold back", "Distributed generation", "Outflow kWh", "Feed-in tariff",
                                     "Net billing", "Photovoltaic system", "PV credit"])
def test_more_net_metering_wording(wording: str) -> None:
    assert _NET_WORDING_RE.search(wording)


def test_net_billing_keeps_the_minus() -> None:
    from backend.tests.services.test_stationary_review_602 import read_elec
    text = ELEC_HEAD + "Net billing customer\nNet kWh-850\n"
    assert [v for v, _ in read_elec(_text_output(text))] == [-0.85]
