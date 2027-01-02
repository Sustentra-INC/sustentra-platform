"""A site, or a fuel and unit, that nets to exactly 0 counts 0 and takes nothing from the rest of its line. Before, the
whole line showed no figure, so one bill of 0 kWh emptied a company's electricity. A part below 0 and a line with nothing
above 0 are as they were.

The real service on the server's own lines (one Company-wide line for electricity and for each fuel). Factors, 2025 GHG
Emission Factors Hub: natural gas 53.06 kg CO2, 1 g CH4 and 0.1 g N2O per MMBtu; eGRID NYUP 240.99, 0.011 and 0.001 lb
per MWh; AR5 CH4 28, N2O 265."""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.services import consolidation_basis as cb
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.services import test_share_totals as shares
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own

SITES = {"KC": "Kansas City Plant", "STL": "St Louis Plant", "CHI": "Chicago Plant"}
POWER = "s2:purchased_energy:electricity:company"
GAS = "s1:stationary:natural-gas:company"
LB_PER_T = 2204.62
KC_100_MWH = 100 * (240.99 + 0.011 * 28 + 0.001 * 265) / LB_PER_T
GAS_100 = 100 * (0.05306 + 0.001e-3 * 28 + 0.0001e-3 * 265)
Record = tuple[str, dict[str, Any]]


def power(site: str, quantity: float, unit: str = "MWh") -> Record:
    record = _elec(quantity, plant=SITES[site], start="2025-01-01", end="2025-12-31")
    return "CT-S2-ELEC", {**record, "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}


def gas(site: str, quantity: float, unit: str = "MMBtu") -> Record:
    record = _gas(quantity, plant=SITES[site])
    return "CT-S1-FUELQTY", {**record, "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}


def steam(site: str, quantity: float) -> Record:
    return "CT-S2-THERMAL", {
        "energy_type": ("steam", None), "activity_quantity": (quantity, "MMBtu"), "activity_unit": ("MMBtu", None),
        "facility_name": (SITES[site], None), "service_period_start": ("2025-03-01", None),
        "service_period_end": ("2025-03-31", None)}


def equity(kc: float, stl: float, chi: float) -> dict[str, Any]:
    return shares.basis("Equity Share", {shares.A: kc, shares.B: stl, shares.C: chi})


def recalculate(*records: Record, basis: dict[str, Any] | None = None, regions: dict[str, str] | None = None,
                stl: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    store = FakeStore()
    for index, (kind, record) in enumerate(records):
        store.add_document(f"D{index}", kind, [record])
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": [shares.KC, stl or shares.STL, shares.CHI], "recalculation": {
            "grid_regions": regions if regions is not None else {**shares.REGIONS, "Chicago Plant": "RFCW"}}}}
    if basis is not None:
        engagement[cb.ATTACHED] = basis
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None, **kwargs)


def line(response: dict[str, Any], key: str) -> dict[str, Any]:
    return next(ln for ln in response["calculation_lines"] if ln["key"] == key)


def no_figure(response: dict[str, Any]) -> list[str]:
    return [i["key"] for i in response["needs_input"] if i["kind"] == "negative_activity_total"]


def scope2(response: dict[str, Any]) -> tuple[float, float]:
    return tuple(response["scope_totals"][s]["total_co2e"] for s in ("scope2_location", "scope2_market"))


def masses(response: dict[str, Any], category: str) -> dict[str, float]:
    return {ln.key if hasattr(ln, "key") else ln["key"]: ln["mass_t"]["CO2"]
            for ln in response["categories"][category]["lines"]}


@pytest.mark.parametrize("zero", [
    [power("STL", 0)],
    [power("STL", 0.3), power("STL", -0.1), power("STL", -0.2)],  # −2.8e-17 in floating point
    [power("STL", 0.1), power("STL", 0.2), power("STL", -0.3)],  # +5.6e-17
    [power("STL", 100000, "kWh"), power("STL", -100)],
], ids=["typed_0", "residue_below", "residue_above", "kwh_and_mwh"])
@pytest.mark.parametrize("first", [True, False])
def test_a_site_at_0_leaves_the_other_sites_counted(zero: list[Record], first: bool) -> None:
    others = [power("KC", 100)]
    response = recalculate(*(zero + others if first else others + zero), with_traces=True)
    company = line(response, POWER)
    assert no_figure(response) == []
    assert company["results"]["total_co2e_t"] == pytest.approx(KC_100_MWH, rel=1e-12)
    assert company["step1"]["total"] == {"quantity": 100, "unit": "MWh"}
    assert company["trace"]["result"]["recomputed"] == pytest.approx(KC_100_MWH, rel=1e-12)
    assert scope2(response) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)
    for basis in ("location_based", "market_based"):
        assert masses(response, f"purchased_electricity_{basis}")["St Louis Plant"] == 0.0  # no residue
    book = build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response, register={}, items=[],
                          exported_by="x")
    summary = {r[0]: r[1] for r in load_workbook(BytesIO(book))["Summary"].iter_rows(min_row=2, values_only=True)}
    assert summary["Scope 2 location-based recalculated (t CO2e)"] == pytest.approx(KC_100_MWH, rel=1e-12)


@pytest.mark.parametrize("share", [100, 50, 0])
def test_a_0_site_counts_at_any_share_and_is_not_marked_as_taken_out_by_it(share: float) -> None:
    response = recalculate(power("KC", 100), power("STL", 0), basis=equity(100, share, 100))
    assert line(response, POWER)["results"]["total_co2e_t"] == pytest.approx(KC_100_MWH, rel=1e-12)
    assert scope2(response) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)
    (site,) = [ln for ln in response["categories"]["purchased_electricity_location_based"]["lines"]
               if ln["key"] == "St Louis Plant"]
    # a share of 0 takes the site out; a part of a real 0 takes nothing
    assert ("consolidated_share_applied" in site["flags"]) is (share == 0)


def test_two_sites_at_0_with_different_shares_raise_no_share_question() -> None:
    response = recalculate(power("KC", 100), power("STL", 0), power("CHI", 0), basis=equity(100, 50, 100))
    assert [i["kind"] for i in response["needs_input"] if i["kind"].startswith("consolidated_share")] == []
    assert scope2(response) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def test_a_0_site_with_no_grid_region_asks_nothing_and_holds_nothing_back() -> None:
    response = recalculate(power("KC", 100), power("STL", 0), regions={"Kansas City Plant": "NYUP"})
    assert [i["kind"] for i in response["needs_input"]] == []
    assert scope2(response) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def test_a_reviewers_decision_that_brings_a_site_to_0_keeps_the_rest_of_the_line() -> None:
    edit = event(POWER, "input|activity.total/D2/D2:1:activity_quantity|recomputed", "edited", -80, "MWh")
    response = recalculate(power("KC", 100), power("STL", 80), power("STL", 50), line_decisions=[edit])
    assert line(response, POWER)["decisions"]["not_applied"] == []
    assert no_figure(response) == []
    assert line(response, POWER)["results"]["total_co2e_t"] == pytest.approx(KC_100_MWH, rel=1e-12)
    assert scope2(response) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def scope2_figures(response: dict[str, Any]) -> list[Any]:
    return [response["scope_totals"][s] for s in ("scope2_location", "scope2_market")]


def decided(bill: str, value: float) -> dict[str, Any]:
    """A reviewer's edit of one bill's MWh in the company line's working."""

    return event(POWER, f"input|activity.total/{bill}/{bill}:1:activity_quantity|recomputed", "edited", value, "MWh")


def after_region_is_lost(records: list[Record], decisions: list[dict[str, Any]], lost: str
                         ) -> tuple[dict[str, Any], dict[str, Any]]:
    """The same records and decisions, with St Louis' grid region and without it (\"Not set\", or a ZIP code served by
    two subregions)."""

    with_region = recalculate(*records, line_decisions=decisions)
    address = "1 Main St, Sugar Grove, IL 60518" if lost == "two_subregions" else "1 Main St, St Louis, MO"
    stl = {**shares.STL, "address": address}
    without = recalculate(*records, line_decisions=decisions, regions={"Kansas City Plant": "NYUP"}, stl=stl)
    return with_region, without


@pytest.mark.parametrize("lost", ["not_set", "two_subregions"])
@pytest.mark.parametrize(("records", "decisions"), [
    ([power("KC", 100), power("STL", 0)], [decided("D1", 50)]),
    ([power("KC", 100), power("STL", 50), power("STL", -50)], [decided("D2", -20)]),
    ([power("KC", 100), power("STL", 0)], [event(POWER, "input|activity.total|recomputed", "edited", 150, "MWh")]),
], ids=["zero_edited_to_50", "cancelling_bills_one_edited", "line_total_decided"])
def test_a_site_at_0_that_a_reviewer_changed_still_asks_for_its_region(records: list[Record],
                                                                      decisions: list[dict[str, Any]],
                                                                      lost: str) -> None:
    with_region, without = after_region_is_lost(records, decisions, lost)
    assert [i["kind"] for i in with_region["needs_input"] if i["kind"] == "grid_region"] == []
    assert [i["facility"] for i in without["needs_input"] if i["kind"] == "grid_region"] == ["St Louis Plant"]
    assert line(with_region, POWER)["results"] is not None and line(without, POWER)["results"] is None
    assert [without["scope_totals"][s] for s in ("scope2_location", "scope2_market")] == [None, None]


@pytest.mark.parametrize("lost", ["not_set", "two_subregions"])
@pytest.mark.parametrize(("records", "decision"), [
    ([power("KC", 100), power("STL", 0)], decided("D1", 50)),
    ([power("KC", 100), power("STL", 50), power("STL", -50)], decided("D2", -20)),
], ids=["zero_edited_to_50", "cancelling_bills_one_edited"])
def test_a_reverted_decision_leaves_the_site_at_0_again(records: list[Record], decision: dict[str, Any],
                                                       lost: str) -> None:
    decision["record"]["decision"] = {"status": "pending", "value": None}  # as a revert to the detected value leaves it
    _, without = after_region_is_lost(records, [decision], lost)
    assert [i for i in without["needs_input"] if i["kind"] == "grid_region"] == []
    assert scope2(without) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def out_of_date(decision: dict[str, Any]) -> dict[str, Any]:
    """An edit made on a figure the bill no longer gives: it is not applied."""

    decision["record"]["decision"]["basis"] = json.dumps(
        {"value": 7, "unit": "MWh", "source": None, "grid_region": "NYUP"})
    return decision


@pytest.mark.parametrize("lost", ["not_set", "two_subregions"])
@pytest.mark.parametrize("edits", [
    lambda: [decided("D1", 20), decided("D2", -20)],
    lambda: [decided("D1", 20), out_of_date(decided("D2", -20))],
], ids=["edits_that_cancel", "one_out_of_date"])
def test_a_site_at_0_with_an_edited_bill_always_asks_for_its_region(edits: Any, lost: str) -> None:
    """Open flag 137: which saved edits still apply is worked out only with a region, so any edit asks for one."""

    with_region, without = after_region_is_lost(
        [power("KC", 100), power("STL", 50), power("STL", -50)], edits(), lost)
    assert [i["facility"] for i in without["needs_input"] if i["kind"] == "grid_region"] == ["St Louis Plant"]
    assert scope2_figures(without) == [None, None]
    assert line(with_region, POWER)["results"] is not None


def test_an_accepted_bill_figure_that_changes_nothing_asks_nothing() -> None:
    accepted = decided("D1", 50)
    accepted["record"]["decision"]["status"] = "accepted"
    _, without = after_region_is_lost([power("KC", 100), power("STL", 50), power("STL", -50)], [accepted], "not_set")
    assert [i for i in without["needs_input"] if i["kind"] == "grid_region"] == []
    assert scope2(without) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def typed(bill: str, value: float, unit: str) -> dict[str, Any]:
    return event(POWER, f"input|activity.total/{bill}/{bill}:1:activity_quantity|recomputed", "edited", value, unit)


@pytest.mark.parametrize(("records", "decision"), [
    ([power("KC", 100), power("STL", 50), power("STL", -50)], typed("D1", 50, "MWh")),
    ([power("KC", 100), power("STL", 0)], typed("D1", 0, "MWh")),
    ([power("KC", 100), power("STL", 50), power("STL", -50)], typed("D1", 50000, "kWh")),
    ([power("KC", 100), power("STL", 50), power("STL", -50)], typed("D1", 50, "mwh")),
    ([power("KC", 100), power("STL", 50000, "kWh"), power("STL", -50)], typed("D1", 50, "MWh")),
    ([power("KC", 100), power("STL", 0)], event(POWER, "input|activity.total|recomputed", "edited", 100, "MWh")),
    ([power("KC", 100), power("STL", 0)], event(POWER, "input|activity.total|recomputed", "edited", 100000, "kWh")),
], ids=["50_over_50", "0_over_0", "in_kwh", "unit_spelling", "bill_in_kwh", "total_as_it_was", "total_in_kwh"])
def test_an_edit_that_changes_nothing_takes_no_figure_away(records: list[Record], decision: dict[str, Any]) -> None:
    _, without = after_region_is_lost(records, [decision], "not_set")
    assert [i for i in without["needs_input"] if i["kind"] == "grid_region"] == []
    assert scope2(without) == pytest.approx((KC_100_MWH, KC_100_MWH), rel=1e-12)


def vehicle(site: str, quantity: float, fuel: str = "gasoline") -> Record:
    return "CT-S1-MOBFUEL", {
        "fuel_type": (fuel, None), "activity_quantity": (quantity, "gal"), "activity_unit": ("gal", None),
        "transaction_date": ("2025-03-01", None), "facility_name": (SITES[site], None)}


@pytest.mark.parametrize("zero", [
    [vehicle("STL", 0)],
    [vehicle("STL", 0.3), vehicle("STL", -0.1), vehicle("STL", -0.2)],
    [vehicle("STL", 0, "diesel")],  # a fuel of its own at 0: its own line, which alone shows no figure
], ids=["site", "residue", "another_fuel"])
def test_vehicle_fuel_with_a_part_at_0_keeps_the_rest_counted(zero: list[Record]) -> None:
    alone = recalculate(vehicle("KC", 100))["scope_totals"]["scope1"]["total_co2e"]
    response = recalculate(vehicle("KC", 100), *zero)
    assert alone > 0
    assert response["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(alone, rel=1e-12)


@pytest.mark.parametrize("zero", [
    [gas("STL", 0, "scf")],
    [gas("STL", 0.3, "scf"), gas("STL", -0.1, "scf"), gas("STL", -0.2, "scf")],
], ids=["typed_0", "residue"])
@pytest.mark.parametrize("share", [100, 50])
def test_a_fuel_and_unit_at_0_leaves_the_rest_of_the_fuels_line(zero: list[Record], share: float) -> None:
    response = recalculate(gas("KC", 100), *zero, basis=equity(100, share, 100))
    assert no_figure(response) == []
    assert line(response, GAS)["results"]["total_co2e_t"] == pytest.approx(GAS_100, rel=1e-12)
    assert response["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(GAS_100, rel=1e-12)


@pytest.mark.parametrize(("records", "key"), [
    ([power("KC", 0), power("STL", 0)], POWER),
    ([power("STL", 0.3), power("STL", -0.1), power("STL", -0.2)], POWER),
    ([power("KC", 100), power("STL", -50), power("STL", 20)], POWER),  # a site below 0: the whole line, as before
    ([gas("KC", 0), gas("STL", 0, "scf")], GAS),
    ([gas("KC", 100), gas("STL", -5, "scf")], GAS),
], ids=["all_0", "all_residue", "a_site_below_0", "gas_all_0", "a_unit_below_0"])
def test_a_line_with_nothing_above_0_or_a_part_below_0_shows_no_figure_as_before(records: list[Record],
                                                                               key: str) -> None:
    response = recalculate(*records)
    assert line(response, key)["results"] is None and no_figure(response) == [key]
    (item,) = [i for i in response["needs_input"] if i["kind"] == "negative_activity_total"]
    assert "the accepted records add up to 0 or less, so this line shows no figure" in item["message"]


def test_steam_has_a_line_per_facility_so_a_0_facility_shows_no_figure_on_its_own_line_only() -> None:
    response = recalculate(steam("STL", 0), steam("KC", 500))
    figures = {ln["label"]: ln["results"] for ln in response["calculation_lines"]}
    assert figures["St Louis Plant"] is None and figures["Kansas City Plant"] is not None
    assert response["categories"]["purchased_steam_location_based"]["total_co2e"] == pytest.approx(
        figures["Kansas City Plant"]["total_co2e_t"], rel=1e-12)
