"""R-3: ``ef_sources_used`` names the source (and edition) each category and scope was actually calculated on.

Fictional data only. What a scope used is read off the counted lines, not off the Methodology choice."""

from __future__ import annotations

from typing import Any

from backend.app.services import ef_source, ef_sources_used
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.calc_trace.recalc_scenarios import run as run_mixed
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.test_ef_source import (
    CFR, CHOICE, COKE, FUELS, HUB24, HUB25, NG, all_four, mmbtu_store, physical_store, run,
)
from backend.tests.services.test_calculation_lines import KC, STL, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from collections.abc import Iterator
import pytest
from backend.tests.methodology_gate_support import gate_open


@pytest.fixture(autouse=True)
def _gate_open_for_the_factor_arithmetic() -> Iterator[None]:
    """These tests compare the factor arithmetic of a default and a chosen source; Claire's Q2 gate (a figure waits for
    Accept on Methodology review) is tested in test_methodology_gate."""

    with gate_open():
        yield


# The name is the source's file name without its extension; ``edition`` is deprecated (the Year column is dropped), the year, never empty.
H25 = {"id": HUB25, "label": "2025 GHG Emission Factors Hub", "edition": "2025"}
H24 = {"id": HUB24, "label": "EPA GHG Emission Factors Hub 2024", "edition": "2024"}
C98 = {"id": CFR, "label": "40 CFR Part 98 Subpart C (Tables C-1 and C-2)", "edition": "eCFR 2026-11-25"}


def used(response: dict[str, Any]) -> dict[str, Any]:
    return response["ef_sources_used"]


def test_a_default_engagement_used_hub_2025_in_every_calculated_category() -> None:
    response = run_mixed(mixed_store(), grid_regions=REGIONS, vehicle_groups=[GROUP_ROAD])
    body = used(response)
    assert body["scopes"] == {"scope1": [H25], "scope2_location": [H25], "scope2_market": [H25]}
    for name in ("stationary_combustion", "mobile_combustion", "purchased_electricity_location_based",
                 "purchased_electricity_market_based"):
        assert response["categories"][name] is not None and body["categories"][name] == [H25], name
    assert body["categories"]["fugitive_refrigerants"] == []  # nothing calculated


def test_an_engagement_with_nothing_counted_lists_no_source() -> None:
    response = run_mixed(FakeStore(), grid_regions=REGIONS)
    body = used(response)
    assert body["scopes"] == {"scope1": [], "scope2_location": [], "scope2_market": []}
    assert all(v == [] for v in body["categories"].values())


def test_scope_1_on_hub_2024_names_hub_2024_and_not_the_default() -> None:
    response = run(mmbtu_store(NG), HUB24)
    body = used(response)
    assert body["scopes"]["scope1"] == [H24]
    assert body["categories"]["stationary_combustion"] == [H24]
    assert body["scopes"]["scope2_location"] == [] and body["scopes"]["scope2_market"] == []  # no Scope 2 data


def test_scope_1_on_subpart_c_names_subpart_c_with_its_edition() -> None:
    body = used(run(all_four(), CFR))
    assert body["scopes"]["scope1"] == [C98]


def test_lines_on_two_sources_list_both_default_first() -> None:
    store = mmbtu_store(COKE)
    store.add_document("S", "CT-S1-FUELQTY", [_gas(1000, "2025-01-01", "2025-12-31", plant="St Louis Plant",
                                                  fuel=FUELS[COKE])])
    stl = "s1:stationary:petroleum-coke-solid:fac-stl2"
    body = used(run(store, events=[event(stl, CHOICE, "edited", CFR)]))
    assert body["categories"]["stationary_combustion"] == [H25, C98]
    assert body["scopes"]["scope1"] == [H25, C98]


def test_a_source_that_could_not_value_the_line_is_not_listed_as_used() -> None:
    # Subpart C has no per-gallon factor: nothing is counted, so nothing is "used" (and Hub 2025 is not either)
    body = used(run(physical_store("Distillate Fuel Oil No. 2", 1000, "gal"), CFR))
    assert body["categories"]["stationary_combustion"] == [] and body["scopes"]["scope1"] == []


def test_scope_2_lists_the_source_chosen_for_it_and_scope_1_keeps_its_own() -> None:
    store = mixed_store()
    choice = {"s1": {"source_id": HUB25, "origin": "default", "flag": ef_source.NO_DECISION},
              "s2": {"source_id": HUB24, "origin": "methodology", "flag": None}}
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "methodology_ef_sources": choice,
                  "settings": {"facilities": [KC, STL], "recalculation": {"grid_regions": REGIONS}}}
    response = EngagementRecalculationService(store, store, store).recalculate(engagement, _own, None)
    body = used(response)
    assert body["scopes"]["scope2_location"] == [H24] and body["scopes"]["scope2_market"] == [H24]
    assert body["scopes"]["scope1"] == [H25]
    assert body["categories"]["purchased_electricity_location_based"] == [H24]


def test_refrigerants_read_no_factor_table() -> None:
    class Result:  # a calculated category
        pass

    body = ef_sources_used.build({"fugitive_refrigerants": Result(), "mobile_combustion": Result()}, [])
    assert body["categories"] == {"fugitive_refrigerants": [], "mobile_combustion": [H25]}
    assert body["scopes"]["scope1"] == [H25]


def test_an_unassigned_fuel_bill_does_not_change_the_source_the_counted_lines_used() -> None:
    # the St Louis coke line is on Subpart C (the whole category is calculated on it); one natural gas bill sits on
    # no line, and its own pass over the unassigned records must not rewrite what was used
    store = mmbtu_store(COKE)
    stl = "s1:stationary:petroleum-coke-solid:fac-stl2"
    store.add_document("S", "CT-S1-FUELQTY", [_gas(1000, "2025-01-01", "2025-12-31", plant="St Louis Plant",
                                                  fuel=FUELS[COKE])])
    store.add_document("U", "CT-S1-FUELQTY", [_gas(500, "2025-01-01", "2025-12-31", plant="Nowhere Plant",
                                                  fuel=FUELS[NG])])
    events = [event(COKE, CHOICE, "edited", CFR), event(stl, CHOICE, "edited", CFR)]
    response = run(store, events=events)
    assert all(i.get("ef_source") == CFR for i in response["categories"]["stationary_combustion"]["details"]["inputs"])
    assert used(response)["categories"]["stationary_combustion"] == [C98]
    assert used(response)["scopes"]["scope1"] == [C98]
