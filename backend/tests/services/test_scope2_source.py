"""R-4: Scope 2 (electricity, steam, heat) is calculated on the emission factor source chosen for the scope.

Expected numbers are worked by hand from the reference tables in reference-data/emission-factors (eGRID total output
rates, lb per MWh; Hub Table 7 for steam and heat), GWP AR5 (CH4 28, N2O 265) and 2,204.62 lb per metric ton:

    subregion   source     CO2 lb    CH4 lb   N2O lb    CO2e lb/MWh  = CO2 + 28 CH4 + 265 N2O
    NYUP        Hub 2025   240.99    0.011    0.001     241.563      (240.99 + 0.308 + 0.265)
    NYUP        Hub 2024   274.559   0.015    0.002     275.509      (274.559 + 0.42 + 0.53)
    RFCE        Hub 2025   594.74    0.036    0.005     597.073      (594.74 + 1.008 + 1.325)
    RFCE        Hub 2024   657.386   0.045    0.006     660.236      (657.386 + 1.26 + 1.59)
    SPNO        Hub 2025   861.925   0.087    0.012     867.541      (861.925 + 2.436 + 3.18)
    SPNO        Hub 2024   952.575   0.100    0.014     959.085      (952.575 + 2.8 + 3.71)
    SRMW        Hub 2025   1238.311  0.132    0.019     1247.042     (1238.311 + 3.696 + 5.035)
    SRMW        Hub 2024   1369.887  0.151    0.022     1379.945     (1369.887 + 4.228 + 5.83)

Steam and heat (Table 7) is the same in both Hubs: 66.33 kg CO2, 1.25 g CH4, 0.125 g N2O per MMBtu. 40 CFR 98 Subpart C
has no electricity and no steam table."""

from __future__ import annotations

from backend.tests.methodology_gate_support import gate_open

from typing import Any

import pytest

from backend.app.services import ef_source, scope2_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.share_basis import move_typed_shares
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own, _workbook_example_store
from backend.tests.services.test_thermal import _thermal

HUB25, HUB24, CFR = "epa_ghg_hub_2025", "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"
LB = 2204.62
ABC = [{"facilityId": "fac-a", "name": "Facility A", "address": "1 Elm St, Albany, NY 12207"},
       {"facilityId": "fac-b", "name": "Facility B", "address": "2 Oak St, Philadelphia, PA 19103"},
       {"facilityId": "fac-c", "name": "Facility C", "address": "500 Atlantic Ave, Boston, MA 02110"}]
WORKBOOK = {"grid_regions": {"Facility A": "NYUP", "Facility B": "RFCE"},
            "certificates": [{"label": "REC 1", "mwh": 400}, {"label": "REC 2", "mwh": 200}]}
MIXED = {"grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}


def co2e_lb(co2: float, ch4: float, n2o: float) -> float:
    return co2 + 28 * ch4 + 265 * n2o


NYUP25, NYUP24 = co2e_lb(240.99, 0.011, 0.001), co2e_lb(274.559, 0.015, 0.002)
RFCE25, RFCE24 = co2e_lb(594.74, 0.036, 0.005), co2e_lb(657.386, 0.045, 0.006)
SPNO25, SPNO24 = co2e_lb(861.925, 0.087, 0.012), co2e_lb(952.575, 0.100, 0.014)
SRMW25, SRMW24 = co2e_lb(1238.311, 0.132, 0.019), co2e_lb(1369.887, 0.151, 0.022)


def run(store: FakeStore, s2: str | None, s1: str | None = None, facilities: list[dict] | None = None,
        traces: bool = False, **recalculation: Any) -> dict[str, Any]:
    engagement: dict[str, Any] = {
        "id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
        "settings": {"facilities": facilities if facilities is not None else [KC, STL], "recalculation": recalculation}}
    if s2 is not None or s1 is not None:
        def scope(source: str | None) -> dict[str, Any]:
            return {"source_id": source or HUB25, "origin": "methodology" if source else "default",
                    "flag": None if source else ef_source.NO_DECISION}
        engagement["methodology_ef_sources"] = {"s1": scope(s1), "s2": scope(s2)}
    engagement = move_typed_shares(engagement)
    with gate_open():  # the factor arithmetic of each source; the Methodology gate is tested in test_methodology_gate
        return EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None,
                                                                               with_traces=traces)


def thermal_store() -> FakeStore:
    store = FakeStore()
    store.add_document("STEAM-JAN", "CT-S2-THERMAL", [_thermal("steam", 1250, "MMBtu")])
    store.add_document("HEAT-Q1", "CT-S2-THERMAL", [_thermal("hot_water", 340, "MMBtu", "Facility A", "2025-01-01",
                                                             "2025-03-31")])
    return store


def steam_by_weight_store() -> FakeStore:
    store = FakeStore()
    store.add_document("STEAM-W", "CT-S2-THERMAL", [_thermal("steam", 980, "klb")])
    return store


def cited(line: dict[str, Any]) -> list[str]:
    """The sources the line's factor steps cite (an input named EF...)."""

    return [i["source"] for step in line["steps"] for name, i in step["inputs"].items() if name.startswith("EF")]


def total(response: dict[str, Any], category: str) -> float:
    return response["categories"][category]["total_co2e"]


# --- electricity on Hub 2024: every number worked by hand ---------------------------------------------------------
def test_hub_2025_default_is_the_hand_worked_baseline() -> None:
    for s2 in (None, HUB25):  # no choice made, and the default chosen: the same, Hub 2025
        response = run(mixed_store(), s2, **MIXED)
        assert total(response, "purchased_electricity_location_based") == pytest.approx(
            (1200 * NYUP25 + 800 * RFCE25) / LB, rel=1e-12)  # 131.4855... + 216.6624... = 348.1479...


def test_scope_2_electricity_on_hub_2024_uses_the_hub_2024_rates() -> None:
    response = run(mixed_store(), HUB24, **MIXED)
    category = response["categories"]["purchased_electricity_location_based"]
    kc, stl = category["lines"]
    assert kc["mass_t"]["CO2"] == pytest.approx(1200 * 274.559 / LB, rel=1e-12)
    assert kc["mass_t"]["CH4"] == pytest.approx(1200 * 0.015 / LB, rel=1e-12)
    assert kc["mass_t"]["N2O"] == pytest.approx(1200 * 0.002 / LB, rel=1e-12)
    assert stl["mass_t"]["CO2"] == pytest.approx(800 * 657.386 / LB, rel=1e-12)
    assert category["total_co2e"] == pytest.approx((1200 * NYUP24 + 800 * RFCE24) / LB, rel=1e-12)
    # the line and the category agree (149.9627... + 239.5827... = 389.5454...)
    lines = {line["key"]: line for line in response["calculation_lines"]}
    assert lines["s2:purchased_energy:electricity:fac-kc01"]["results"]["total_co2e_t"] == pytest.approx(
        1200 * NYUP24 / LB, rel=1e-12)
    assert lines["s2:purchased_energy:electricity:fac-stl2"]["results"]["total_co2e_t"] == pytest.approx(
        800 * RFCE24 / LB, rel=1e-12)
    assert response["scope_totals"]["scope2_location"]["total_co2e"] == pytest.approx(
        (1200 * NYUP24 + 800 * RFCE24) / LB, rel=1e-12)
    assert cited(kc) == ["EPA GHG Emission Factors Hub 2024, Table 6, row 347"] * 3  # NYUP, as the table lists it
    assert cited(stl) == ["EPA GHG Emission Factors Hub 2024, Table 6, row 349"] * 3  # RFCE
    default = run(mixed_store(), HUB25, **MIXED)["categories"]["purchased_electricity_location_based"]["lines"][0]
    assert cited(default) == ["2025 GHG Emission Factors Hub, Table 6, row 353"] * 3


def test_market_based_with_certificates_uses_the_same_source() -> None:
    # workbook example: Facility A 1,200 MWh NYUP, Facility B 800 MWh RFCE, 600 certificates cover 30%: 70% remains
    before = run(_workbook_example_store(), HUB25, facilities=ABC, **WORKBOOK)
    after = run(_workbook_example_store(), HUB24, facilities=ABC, **WORKBOOK)
    assert total(before, "purchased_electricity_market_based") == pytest.approx(
        0.7 * (1200 * NYUP25 + 800 * RFCE25) / LB, rel=1e-12)  # 243.7035...
    assert total(after, "purchased_electricity_market_based") == pytest.approx(
        0.7 * (1200 * NYUP24 + 800 * RFCE24) / LB, rel=1e-12)  # 272.6817...
    assert total(after, "purchased_electricity_location_based") == pytest.approx(
        (1200 * NYUP24 + 800 * RFCE24) / LB, rel=1e-12)  # 389.5454...


def test_a_region_found_from_the_zip_code_is_valued_on_the_chosen_source() -> None:
    # Kansas City 64105 is SPNO and St Louis 63101 is SRMW (EPA's ZIP table): no region is entered
    response = run(mixed_store(), HUB24, grid_regions={})
    assert total(response, "purchased_electricity_location_based") == pytest.approx(
        (1200 * SPNO24 + 800 * SRMW24) / LB, rel=1e-12)  # 522.0410... + 500.7466... = 1022.7876...
    default = run(mixed_store(), HUB25, grid_regions={})
    assert total(default, "purchased_electricity_location_based") == pytest.approx(
        (1200 * SPNO25 + 800 * SRMW25) / LB, rel=1e-12)  # 472.2125... + 452.5195... = 924.7320...


def test_a_consolidated_share_is_applied_on_top_of_the_chosen_source() -> None:
    # Kansas City at 60%: 0.6 x 1200 MWh NYUP + St Louis in full (800 MWh RFCE)
    kwargs = {**MIXED, "consolidated_shares": {"fac-kc01": 60.0}}
    before = run(mixed_store(), HUB25, **kwargs)["scope_totals"]["scope2_location"]["total_co2e"]
    after = run(mixed_store(), HUB24, **kwargs)["scope_totals"]["scope2_location"]["total_co2e"]
    assert before == pytest.approx((0.6 * 1200 * NYUP25 + 800 * RFCE25) / LB, rel=1e-12)  # 295.5537...
    assert after == pytest.approx((0.6 * 1200 * NYUP24 + 800 * RFCE24) / LB, rel=1e-12)  # 329.5603...


def test_the_trace_cites_the_source_the_line_was_calculated_on() -> None:
    response = run(mixed_store(), HUB24, traces=True, **MIXED)
    line = next(ln for ln in response["calculation_lines"] if ln["key"].endswith("electricity:fac-kc01"))
    method = next(c for c in line["trace"]["choices"] if c["id"] == "method")
    assert method["options"][0]["citation"]["citation"] == "EPA GHG Emission Factors Hub 2024"
    default = run(mixed_store(), HUB25, traces=True, **MIXED)
    line = next(ln for ln in default["calculation_lines"] if ln["key"].endswith("electricity:fac-kc01"))
    method = next(c for c in line["trace"]["choices"] if c["id"] == "method")
    assert method["options"][0]["citation"]["citation"] == "2025 GHG Emission Factors Hub"


# --- Scope 1 and the default source do not move -------------------------------------------------------------------
FIXTURES: dict[str, Any] = {
    "mixed": (mixed_store, None, MIXED),
    "mixed_company": (mixed_store, None, {**MIXED, "reported_lines": {"s1:stationary:natural-gas:fac-kc01": 3400.0}}),
    "mixed_share": (mixed_store, None, {**MIXED, "consolidated_shares": {"fac-kc01": 60.0}}),
    "mixed_zip": (mixed_store, None, {}),
    "workbook": (_workbook_example_store, ABC, WORKBOOK),
    "thermal": (thermal_store, ABC, {}),
    "steam_by_weight": (steam_by_weight_store, ABC, {"steam_heat_content": {"Facility C": 1100.0}}),
}
SCOPE1 = ("stationary_combustion", "mobile_combustion", "fugitive_refrigerants")


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_scope_1_is_identical_whatever_source_scope_2_uses(name: str) -> None:
    make, facilities, kw = FIXTURES[name]
    base = run(make(), None, facilities=facilities, **kw)
    for s2 in (HUB25, HUB24, CFR):
        other = run(make(), s2, facilities=facilities, **kw)
        for category in SCOPE1:
            assert other["categories"][category] == base["categories"][category], (name, s2, category)
        assert other["scope_totals"]["scope1"] == base["scope_totals"]["scope1"]
        scope1_lines = lambda r: {  # noqa: E731
            ln["key"]: ln["results"] for ln in r["calculation_lines"] if str(ln.get("key")).startswith("s1:")}
        assert scope1_lines(other) == scope1_lines(base)


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_the_default_scope_2_source_changes_nothing_at_all(name: str) -> None:
    make, facilities, kw = FIXTURES[name]
    base = run(make(), None, facilities=facilities, **kw)
    chosen = run(make(), HUB25, facilities=facilities, **kw)
    base.pop("ef_sources"), chosen.pop("ef_sources")  # the choice's own origin differs (default vs methodology)
    assert chosen == base


def test_scope_1_choice_does_not_move_scope_2() -> None:
    base = run(mixed_store(), HUB25, **MIXED)
    other = run(mixed_store(), HUB25, s1=HUB24, **MIXED)
    assert other["scope_totals"]["scope2_location"] == base["scope_totals"]["scope2_location"]
    assert other["scope_totals"]["scope2_market"] == base["scope_totals"]["scope2_market"]


# --- steam and heat -----------------------------------------------------------------------------------------------
def test_steam_and_heat_on_hub_2024_give_the_same_numbers_and_cite_hub_2024() -> None:
    expected_steam = 1250 * 66.33 / 1000 + 1250 * 1.25 / 1e6 * 28 + 1250 * 0.125 / 1e6 * 265  # 82.99765625
    expected_heat = 340 * 66.33 / 1000 + 340 * 1.25 / 1e6 * 28 + 340 * 0.125 / 1e6 * 265
    for s2 in (HUB25, HUB24):
        response = run(thermal_store(), s2, facilities=ABC)
        assert total(response, "purchased_steam_location_based") == pytest.approx(expected_steam, rel=1e-12)
        assert total(response, "purchased_heating_location_based") == pytest.approx(expected_heat, rel=1e-12)
    line = run(thermal_store(), HUB24, facilities=ABC)["categories"]["purchased_steam_location_based"]["lines"][0]
    assert cited(line) == ["EPA GHG Emission Factors Hub 2024, Table 7, row 402"] * 3
    default = run(thermal_store(), HUB25, facilities=ABC)["categories"]["purchased_steam_location_based"]["lines"][0]
    assert cited(default) == ["2025 GHG Emission Factors Hub, Table 7, row 410"] * 3


# --- a source with no Scope 2 table: never another source in its place --------------------------------------------
def test_subpart_c_has_no_electricity_factors_so_nothing_is_calculated_and_nothing_replaces_it() -> None:
    response = run(mixed_store(), CFR, **MIXED)
    assert response["categories"]["purchased_electricity_location_based"] is None
    assert response["categories"]["purchased_electricity_market_based"] is None
    assert response["scope_totals"]["scope2_location"] is None and response["scope_totals"]["scope2_market"] is None
    item = next(n for n in response["needs_input"] if n["kind"] == "scope2_ef_source")
    assert item["category"] == "purchased_electricity" and item["ef_source"] == CFR and item["scope"] == "s2"
    assert item["reason"] == ef_source.NO_FACTOR and item["options"] == [HUB25]
    assert "40 CFR Part 98 Subpart C (Tables C-1 and C-2) has no electricity (eGRID subregion) factors" in item["message"]
    assert "Methodology review" in item["message"]
    lines = {ln["key"]: ln for ln in response["calculation_lines"]}
    for key in ("s2:purchased_energy:electricity:fac-kc01", "s2:purchased_energy:electricity:fac-stl2"):
        assert lines[key]["results"] is None and lines[key]["status"] == ef_source.NO_FACTOR
        assert lines[key]["inputs_incomplete"] is True and lines[key]["step1"]["rows"]  # the bills stay, uncounted
        assert all(row["counted_in_base"] is None for row in lines[key]["step1"]["rows"])
    # Scope 1 (on the default source) is calculated as before
    assert total(response, "stationary_combustion") == pytest.approx(
        run(mixed_store(), None, **MIXED)["categories"]["stationary_combustion"]["total_co2e"], rel=1e-12)
    assert response["ef_sources_used"]["scopes"]["scope2_location"] == []


def test_subpart_c_for_steam_and_heat_reports_the_gap_and_keeps_the_page_up() -> None:
    for store, facilities, kw in ((thermal_store(), ABC, {}), (steam_by_weight_store(), ABC,
                                                              {"steam_heat_content": {"Facility C": 1100.0}}),
                                  (steam_by_weight_store(), ABC, {})):
        response = run(store, CFR, facilities=facilities, **kw)
        assert response["categories"].get("purchased_steam_location_based") is None
        assert response["categories"].get("purchased_heating_location_based") is None
        assert not any(n["kind"] == "calculation_lines" for n in response["needs_input"])  # no page-wide failure
        steam = next(ln for ln in response["calculation_lines"] if ln["key"] == "s2:purchased_energy:steam:fac-c")
        assert steam["results"] is None and steam["status"] == ef_source.NO_FACTOR
        asked = [n for n in response["needs_input"] if n["kind"] == "scope2_ef_source"]
        assert asked and all(n["options"] == [HUB25] for n in asked)


def test_scope_2_sources_used_follow_the_choice() -> None:
    used = run(mixed_store(), HUB24, **MIXED)["ef_sources_used"]
    assert [s["id"] for s in used["scopes"]["scope2_location"]] == [HUB24]
    assert [s["id"] for s in used["scopes"]["scope2_market"]] == [HUB24]
    assert [s["id"] for s in used["scopes"]["scope1"]] == [HUB25]
    assert [s["id"] for s in used["categories"]["purchased_electricity_location_based"]] == [HUB24]


def test_a_blocked_category_raises_no_second_consolidated_share_item() -> None:
    response = run(mixed_store(), CFR, consolidated_shares={"fac-kc01": 60.0}, **MIXED)
    kinds = {n["key"] for n in response["needs_input"] if n["kind"] == "consolidated_share"}
    assert "consolidated_share:electricity" not in kinds
    assert any(n["kind"] == "scope2_ef_source" for n in response["needs_input"])


def test_steam_fuel_and_efficiency_cites_the_scope_2_sources_table_1() -> None:
    from backend.app.reference.emission_factor_loader import emission_factor_source
    from backend.app.services.calc_trace import _thermal_ef

    for source, name in ((HUB24, "Hub 2024"), (HUB25, "2025 GHG Emission Factors Hub")):
        reference = emission_factor_source(source)
        view = scope2_source.view(emission_factor_source(HUB25), source)
        found = _thermal_ef.fuel_factors(view)
        assert all(name in str(cite.citation) for _, cite in found.values())
        assert found["CO2"][0] == 53.06 == float(reference.stationary_fuel("Natural Gas")["per_energy"][
            "co2_kg_per_mmbtu"])
