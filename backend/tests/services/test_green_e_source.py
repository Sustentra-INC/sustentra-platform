"""The 2025 Green-e residual mix as an accepted Scope 2 source: market-based electricity not covered by certificates reads
it and nothing else; it gives CO2 only."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.reference.emission_factor_loader import EmissionFactorNotFoundError, emission_factor_source
from backend.app.services import ef_source
from backend.app.services.calc_trace._line import reference_source
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.conftest import one_line_per_facility
from backend.tests.methodology_gate_support import HUB, ef_accepted
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import _own
from backend.tests.services.test_egrid_source import (EGRID, GREEN_E, LB_PER_T, LOCATION, MARKET, MWH, STEAM,
                                                      electricity, run)

NAME = "2025 Green-e Residual Mix Emissions Rates (2023 Data)"
SCOPE_2_MARKET = "scope2_market_total"

# "Adjusted System Mix (lbs / MWh)", checked by eye on the rendered pages: subregion -> (page, table row, lb CO2 per MWh)
PUBLISHED = {
    "AKGD": (2, 1, 909.11), "AKMS": (2, 2, 530.77), "AZNM": (2, 3, 705.24), "CAMX": (2, 4, 432.68),
    "ERCT": (2, 5, 820.72), "FRCC": (2, 6, 798.66), "HIMS": (2, 7, 1123.37), "HIOA": (2, 8, 1489.55),
    "MROE": (2, 9, 1397.78), "MROW": (2, 10, 971.10), "NEWE": (2, 11, 539.33), "NWPP": (2, 12, 652.88),
    "NYCW": (2, 13, 864.47), "NYLI": (2, 14, 1180.67), "NYUP": (2, 15, 242.11), "PRMS": (2, 16, 1543.07),
    "RFCE": (2, 17, 596.97), "RFCM": (2, 18, 983.23), "RFCW": (2, 19, 913.15), "RMPA": (3, 1, 1059.79),
    "SPNO": (3, 2, 1010.09), "SPSO": (3, 3, 1016.66), "SRMV": (3, 4, 742.93), "SRMW": (3, 5, 1278.85),
    "SRSO": (3, 6, 851.39), "SRTV": (3, 7, 898.49), "SRVC": (3, 8, 598.95),
}


def residual_t(rows: dict[str, str] | None = None, covered_mwh: float = 0) -> float:
    rows = rows or REGIONS
    left = 1 - covered_mwh / sum(MWH.values())
    return left * sum(MWH[name] * PUBLISHED[rows[name]][2] for name in MWH) / LB_PER_T


def market(response: dict[str, Any]) -> dict[str, Any]:
    return response["categories"][MARKET]


def assert_co2_only(response: dict[str, Any], co2_t: float) -> None:
    mass = market(response)["total_mass_t"]
    assert mass["CO2"] == pytest.approx(co2_t)
    assert mass["CH4"] is None and mass["N2O"] is None and market(response)["total_co2e"] is None
    assert response["rollup"]["nodes"][SCOPE_2_MARKET]["co2e_t"] is None


def test_all_27_subregions_read_as_printed_with_page_and_row_and_co2_only() -> None:
    ref = emission_factor_source(GREEN_E)
    assert [r["egrid_subregion"] for r in ref.data["electricity_residual"]] == list(PUBLISHED)
    assert set(PUBLISHED) == {r["egrid_subregion"] for r in emission_factor_source(EGRID).egrid_subregions()}
    for code, (page, row, rate) in PUBLISHED.items():
        factors = ref.electricity_residual(code)
        assert list(factors) == ["CO2"] and factors["CO2"].value == rate, code
        assert (factors["CO2"].unit, factors["CO2"].source) == ("lb per MWh", f"{NAME}, page {page}, row {row}")
    cite = reference_source(f"{NAME}, page 3, row 1")
    assert (cite.dataset, cite.table, cite.row, cite.edition) == (NAME, "page 3", 1, "2025")
    for missing in (lambda: ref.electricity_residual("US Average"), lambda: ref.electricity("CAMX"), ref.steam_heat):
        with pytest.raises(EmissionFactorNotFoundError):
            missing()


@pytest.mark.parametrize("location_source", [HUB, EGRID])
def test_market_based_reads_green_e_for_co2_only_and_location_based_never_does(location_source: str) -> None:
    response = run((location_source, GREEN_E))
    alone = run((location_source,))
    assert response["categories"][LOCATION] == alone["categories"][LOCATION]
    assert_co2_only(response, residual_t())
    assert "no_residual_mix_factor" in market(response)["flags"]
    assert [s["id"] for s in response["ef_sources_used"]["categories"][MARKET]] == [GREEN_E]
    assert [s["id"] for s in response["ef_sources_used"]["categories"][LOCATION]] == [location_source]
    assert f"{NAME}, page " in json.dumps(market(response)) and f"{NAME}, page " not in json.dumps(
        response["categories"][LOCATION])


@pytest.mark.parametrize("covered", [500, 2000])
def test_certificates_leave_only_the_uncovered_part_to_green_e(covered: int) -> None:
    response = run((HUB, GREEN_E), certificates=[{"label": "REC", "mwh": covered}])
    if covered == sum(MWH.values()):  # nothing left to read a factor for
        assert set(market(response)["total_mass_t"].values()) == {0.0}
    else:
        assert_co2_only(response, residual_t(covered_mwh=covered))


def test_steam_is_untouched_and_the_residual_mix_is_no_lines_source() -> None:
    response = run((HUB, EGRID, GREEN_E))
    assert response["categories"][STEAM] == run((HUB,))["categories"][STEAM]
    for line in electricity(response):
        pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
        assert [o["id"] for o in pick["options"] if o["available"]] == [HUB, EGRID]
        assert GREEN_E not in [o["id"] for o in pick["options"]]
    # Hub 2024 and 40 CFR Part 98 are there for the stationary panel's dropdown (PRO-162); Green-e is no line's source.
    assert {o["id"] for o in response["ef_sources"]["options"]} == {
        HUB, EGRID, "epa_ghg_hub_2024", "epa_40cfr98_subpart_c"}
    egrid_steam = run((EGRID, GREEN_E))  # eGRID is the only accepted source a line could read: no pick to make
    assert "eGRID2023 has no steam and heat factors" in egrid_steam["methodology_gate"]["categories"][STEAM]["message"]


def test_green_e_alone_has_no_location_source_so_electricity_stays_empty() -> None:
    response = run((GREEN_E,))
    assert response["categories"][LOCATION] is None and response["categories"][MARKET] is None
    assert any(NAME in n["message"] and "has no electricity" in n["message"] for n in response["needs_input"])
    json.dumps(response, allow_nan=False)


def test_a_region_with_no_residual_rate_leaves_market_based_empty() -> None:
    facilities = [{**KC, "gridRegion": "US Average"}, STL]
    response = run((HUB, GREEN_E), facilities=facilities)
    assert response["categories"][LOCATION]["total_co2e"] > 0
    assert set(market(response)["total_mass_t"].values()) == {None}


def test_a_region_picked_on_the_line_takes_that_subregions_residual_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    one_line_per_facility(monkeypatch)
    facilities = [{**KC, "address": "1 Main Street, Amawalk, NY 10501"}, STL]
    regions = {KC["name"]: "NYUP", STL["name"]: "RFCE"}
    before = next(ln for ln in electricity(run((HUB, GREEN_E), facilities=facilities, regions=regions))
                  if "kc01" in ln["key"])
    picked = run((HUB, GREEN_E), [event(before["key"], "choice|grid_region|", "edited", "NYCW")],
                 facilities=facilities, regions=regions)
    assert_co2_only(picked, residual_t({KC["name"]: "NYCW", STL["name"]: "RFCE"}))


@pytest.mark.parametrize("accepted", [(HUB,), (EGRID,), (HUB, EGRID)])
def test_without_green_e_accepted_nothing_reads_or_lists_it(accepted: tuple[str, ...]) -> None:
    text = json.dumps(run(accepted))
    assert GREEN_E not in text and NAME not in text


def test_a_green_e_mention_beside_another_source_maps_as_before() -> None:
    assert ef_source.normalise("EPA Hub 2025 and Green-e residual mix") == HUB
    assert ef_source.normalise("Green-e and DESNZ") is None
    assert ef_source.normalise("Green-e residual mix") == GREEN_E


@pytest.mark.parametrize("s1", [(GREEN_E,), (EGRID,), (GREEN_E, HUB), ("epa_40cfr98_subpart_c", GREEN_E)])
def test_a_source_with_no_fuel_factors_accepted_for_scope_1_never_crashes_or_invents_one(s1: tuple[str, ...]) -> None:
    store = mixed_store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL], "recalculation": {"grid_regions": REGIONS,
                                                                          "vehicle_groups": [GROUP_ROAD]}},
                  "methodology_ef_sources": ef_accepted(s1=s1)}
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=True)
    json.dumps(response, allow_nan=False)
    scope_1 = response["scope_totals"]["scope1"]
    if len(s1) == 1:
        assert scope_1 is None or scope_1["total_co2e"] is None
