"""PRO-117: a missing factor stays empty. Market-based reads the residual mix and supplier factors only, never the
location factor; a total that depends on a missing gas, or on a fuel the accepted source has no factor for, is empty."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook

from backend.app.reference.emission_factor_loader import Factor
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.workpaper_export_service import build_workbook
from backend.tests.methodology_gate_support import ef_accepted
from backend.tests.residual_fixture import use_residual
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.test_calculation_lines import GAS_KC, KC, STL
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


@pytest.mark.parametrize("certificates", [[], [{"label": "REC", "mwh": 500}]], ids=["none", "part"])
@pytest.mark.parametrize("s2", [(HUB,), (HUB, GREEN_E)], ids=["hub", "green_e_not_loaded"])
def test_with_no_residual_factors_market_based_is_empty_and_location_based_is_not(
        certificates: list[dict], s2: tuple[str, ...]) -> None:
    response = run(mixed_store(), s2=s2, certificates=certificates, reported={"scope2_market_total": 100.0})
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
    assert response["ef_sources_used"]["scopes"]["scope2_market"] == []
    assert all(check["ok"] is not False for check in response["rollup"]["checks"])


def test_certificates_covering_everything_leave_nothing_to_look_up() -> None:
    response = run(mixed_store(), certificates=[{"label": "REC", "mwh": 5000}])
    assert response["categories"][MARKET]["total_co2e"] == 0
    assert "no_residual_mix_factor" not in response["categories"][MARKET]["flags"]


def test_a_residual_source_with_co2_only_gives_co2_and_no_total(monkeypatch: pytest.MonkeyPatch) -> None:
    use_residual(monkeypatch, lambda region: {"CO2": Factor(1000.0, "lb per MWh", "fixture")})
    response = run(mixed_store())
    market = response["categories"][MARKET]
    assert market["total_mass_t"]["CO2"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert (market["total_mass_t"]["CH4"], market["total_mass_t"]["N2O"], market["total_co2e"]) == (None, None, None)
    nodes = response["rollup"]["nodes"]
    assert nodes["scope2_market_co2"]["mass_t"] == pytest.approx(2000 * 1000.0 / 2204.62)
    assert nodes["scope2_market_ch4"]["mass_t"] is None and nodes["scope2_market_total"]["co2e_t"] is None


def test_steam_with_no_supplier_factor_has_no_market_based_figure() -> None:
    store = FakeStore()
    store.add_document("ST", "CT-S2-THERMAL", [_thermal("steam", 500, "MMBtu", KC["name"])])
    response = run(store)
    assert response["categories"]["purchased_steam_location_based"]["total_co2e"] > 0
    assert response["categories"]["purchased_steam_market_based"]["total_co2e"] is None
    assert response["scope_totals"]["scope2_market"]["total_co2e"] is None


def test_the_workpaper_export_takes_empty_market_based_figures() -> None:
    response = run(mixed_store())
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
