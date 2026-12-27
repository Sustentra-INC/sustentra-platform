"""PRO-117: a missing factor stays empty, and nothing is taken from another source. With a residual mix source accepted,
market-based electricity reads it only; a total that depends on a missing gas, or on a fuel the accepted source has no
factor for, is empty."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.reference.emission_factor_loader import Factor
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.test_calculation_lines import ELEC_STL, GAS_KC, KC, STL
from backend.tests.services.test_calculation_lines import _gas as _gas_record
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_thermal import _thermal

HUB, CFR, GREEN_E = "epa_ghg_hub_2025", "epa_40cfr98_subpart_c", "green_e_residual_mix_2025"
MARKET = "purchased_electricity_market_based"
LOCATION = "purchased_electricity_location_based"


def run(store: FakeStore, s1: tuple[str, ...] = (HUB,), s2: tuple[str, ...] = (HUB,), **recalculation: Any) -> dict:
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s1=s1, s2=s2),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD], **recalculation}}}
    return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)


def comparison(response: dict, key: str) -> dict:
    return next(c for c in response["comparisons"] if c["key"] == key)


CERTS = [[], [{"label": "REC", "mwh": 500}]]


@pytest.mark.parametrize("certificates", CERTS, ids=["none", "part"])
def test_with_no_residual_source_accepted_market_based_reads_the_accepted_source(certificates: list[dict]) -> None:
    response = run(mixed_store(), certificates=certificates)
    location = response["categories"][LOCATION]["total_co2e"]
    covered = 500 / 2000 if certificates else 0.0
    assert response["categories"][MARKET]["total_co2e"] == pytest.approx(location * (1 - covered), rel=1e-12)
    assert "no_residual_mix_factor" not in response["categories"][MARKET]["flags"]
    assert [s["id"] for s in response["ef_sources_used"]["categories"][MARKET]] == [HUB]


@pytest.mark.parametrize("certificates", CERTS, ids=["none", "part"])
def test_with_green_e_accepted_and_not_loaded_market_based_is_empty_and_location_based_is_not(
        certificates: list[dict]) -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E), certificates=certificates,
                   reported={"scope2_market_total": 100.0})
    assert response["categories"][LOCATION]["total_co2e"] == pytest.approx(348.14798, abs=1e-5)
    market = response["categories"][MARKET]
    assert market["total_co2e"] is None
    assert market["total_mass_t"] == {"CO2": None, "CH4": None, "N2O": None}
    assert all(set(line["mass_t"].values()) == {None} for line in market["lines"])
    assert "no_residual_mix_factor" in market["flags"]
    assert response["scope_totals"]["scope2_market"]["total_co2e"] is None
    row = comparison(response, "scope2_market_total")
    assert (row["status"], row["reason"], row["recalculated"]) == ("not_recalculated", "factor_not_available", None)
    for node in ("scope2_market_total", "inventory_market_total", "purchased_electricity_market_total"):
        found = response["rollup"]["nodes"][node]
        assert (found["co2e_t"], found["status"]) == (None, "incomplete"), node
    assert response["rollup"]["nodes"]["scope2_location_total"]["co2e_t"] is not None
    assert response["ef_sources_used"]["categories"][MARKET] == []
    assert all(check["ok"] is not False for check in response["rollup"]["checks"])
    assert any("isn't available in Sustentra yet" in i["message"] for i in response["ef_sources"]["open_items"])


def test_certificates_covering_everything_leave_nothing_to_look_up() -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E), certificates=[{"label": "REC", "mwh": 5000}])
    assert response["categories"][MARKET]["total_co2e"] == 0
    assert "no_residual_mix_factor" not in response["categories"][MARKET]["flags"]


def _fixture_residual(monkeypatch: pytest.MonkeyPatch, factors: dict[str, Factor]) -> None:
    """A stand-in for the residual source's values (none are loaded): the test's own figures, not published ones."""

    monkeypatch.setattr(EngagementRecalculationService, "_residual_factors", staticmethod(lambda inputs: factors))


def test_a_residual_source_with_co2_only_gives_co2_and_no_total(monkeypatch: pytest.MonkeyPatch) -> None:
    _fixture_residual(monkeypatch, {"CO2": Factor(1000.0, "lb per MWh", "fixture")})
    response = run(mixed_store(), s2=(HUB, GREEN_E))
    market = response["categories"][MARKET]
    assert market["total_mass_t"]["CO2"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert (market["total_mass_t"]["CH4"], market["total_mass_t"]["N2O"], market["total_co2e"]) == (None, None, None)
    nodes = response["rollup"]["nodes"]
    assert nodes["scope2_market_co2"]["mass_t"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert nodes["scope2_market_ch4"]["mass_t"] is None and nodes["scope2_market_total"]["co2e_t"] is None


def test_a_factor_decided_on_a_line_does_not_reach_the_residual_part(monkeypatch: pytest.MonkeyPatch) -> None:
    residual = {gas: Factor(10.0, "lb per MWh", "fixture") for gas in ("CO2", "CH4", "N2O")}
    _fixture_residual(monkeypatch, residual)
    before = run(mixed_store(), s2=(HUB, GREEN_E))
    after = run_decided(event(ELEC_STL, "input|ef.CO2|recomputed", "edited", 500.0, "lb/MWh"))
    assert after["categories"][LOCATION]["total_co2e"] != before["categories"][LOCATION]["total_co2e"]
    assert after["categories"][MARKET]["total_mass_t"] == before["categories"][MARKET]["total_mass_t"]


def run_decided(*decisions: dict) -> dict:
    store = mixed_store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s2=(HUB, GREEN_E)),
                  "settings": {"facilities": [KC, STL], "recalculation": {
                      "grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}}}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=list(decisions))


def test_steam_market_based_reads_the_accepted_source_as_before() -> None:
    store = FakeStore()
    store.add_document("ST", "CT-S2-THERMAL", [_thermal("steam", 500, "MMBtu", KC["name"])])
    response = run(store, s2=(HUB, GREEN_E))
    location = response["categories"]["purchased_steam_location_based"]["total_co2e"]
    assert location > 0
    assert response["categories"]["purchased_steam_market_based"]["total_co2e"] == location


def test_the_workpaper_export_takes_empty_market_based_figures() -> None:
    response = run(mixed_store(), s2=(HUB, GREEN_E))
    book = load_workbook(BytesIO(build_workbook(engagement={"name": "E", "settings": {}}, recalculation=response,
                                                register={}, items=[], exported_by="x")))
    summary = {row[0]: row[1] for row in book["Summary"].iter_rows(values_only=True, max_col=2) if row[0]}
    assert summary["Scope 2 market-based recalculated (t CO2e)"] in (None, "")


# --- a factor missing from the accepted source holds the whole category ----------------------------------------------
def test_a_fuel_the_accepted_source_cannot_value_leaves_no_category_or_scope_1_total() -> None:
    response = run(mixed_store(), s1=(CFR,))  # Subpart C holds no mobile factors
    assert response["categories"]["mobile_combustion"] is None
    assert response["scope_totals"]["scope1"] is None
    assert response["rollup"]["nodes"]["scope1_total"]["co2e_t"] is None
    assert response["categories"][LOCATION] is not None


def test_a_scope_2_source_with_no_table_leaves_no_scope_2_total_anywhere() -> None:
    response = run(mixed_store(), s2=(CFR,))
    assert response["scope_totals"]["scope2_location"] is None and response["scope_totals"]["scope2_market"] is None
    for node in ("scope2_location_total", "scope2_market_total", "inventory_location_total"):
        assert response["rollup"]["nodes"][node]["co2e_t"] is None, node
    assert response["scope_totals"]["scope1"] is not None


def test_a_stationary_fuel_the_source_cannot_value_leaves_no_partial_category_or_scope_total() -> None:
    store = mixed_store()  # natural gas in therms (Subpart C values it) beside fuel oil in gallons (it does not)
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    response = run(store, s1=(CFR,))
    assert response["categories"]["stationary_combustion"] is None
    assert response["scope_totals"]["scope1"] is None
    assert response["rollup"]["nodes"]["stationary_combustion_total"]["co2e_t"] is None
    gas = next(ln for ln in response["calculation_lines"] if ln["key"] == GAS_KC)
    assert gas["results"]["total_co2e_t"] > 0  # the lines the source can value still show their own figure


def test_two_scope_2_sources_with_electricity_unpicked_leave_no_partial_scope_2_total() -> None:
    store = mixed_store()
    store.add_document("ST", "CT-S2-THERMAL", [_thermal("steam", 500, "MMBtu", KC["name"])])
    response = run(store, s2=(HUB, "egrid_2023"))
    assert response["categories"]["purchased_steam_location_based"]["total_co2e"] > 0  # only the Hub has steam
    assert response["categories"][LOCATION] is None
    assert response["scope_totals"]["scope2_location"] is None
    for node in ("scope2_location_total", "inventory_location_total"):
        assert response["rollup"]["nodes"][node]["co2e_t"] is None, node


def test_a_mixed_line_with_one_run_lacking_a_factor_has_no_line_total_but_keeps_the_worked_rows() -> None:
    store = FakeStore()
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31")])
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    response = run(store, s1=(CFR,))
    lines = [ln for ln in response["calculation_lines"] if ln.get("failed_runs")]
    assert lines
    for line in lines:
        assert line["results"]["total_co2e_t"] is None and line["results"]["sum_co2e_t"] is None


def test_a_heat_content_out_of_range_is_not_a_missing_factor() -> None:
    store = FakeStore()
    oil = _gas_record(1000, "2025-01-01", "2025-01-31", fuel="Distillate Fuel Oil No. 2")
    store.add_document("OIL", "CT-S1-FUELQTY", [
        {**oil, "activity_quantity": (1000, "gal"), "activity_unit": ("gal", None)}])
    store.add_document("GAS", "CT-S1-FUELQTY", [_gas_record(500, "2025-01-01", "2025-01-31", plant="St Louis Plant")])
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": ef_accepted(s1=(CFR,)), "settings": {"facilities": [KC, STL]}}
    key = "s1:stationary:distillate-fuel-oil-no-2:fac-kc01"
    decided = [event(key, "input|hhv|recomputed", "edited", 138.0, "MMBtu/gal")]
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, line_decisions=decided)
    assert any(n.get("reason") == "hhv_implausible" for n in response["needs_input"])
    assert response["categories"]["stationary_combustion"] is not None  # as before: the natural gas still counts
    line = next(ln for ln in response["calculation_lines"] if ln["key"] == key)
    assert line["results"]["total_co2e_t"] == 0 and "hhv_implausible" in line["flags"]
