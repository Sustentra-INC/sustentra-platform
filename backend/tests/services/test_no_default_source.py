"""PRO-116: no default emission factor source. Mobile reads the accepted Scope 1 source, a source that is not loaded or
lacks the factor leaves the figures empty (never another source's), and with several accepted sources a line stays empty
until the reviewer picks one of them on it."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.methodology_gate_support import HUB, ef_accepted
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import _own

HUB24, CFR, EGRID = "epa_ghg_hub_2024", "epa_40cfr98_subpart_c", "egrid_2023"
CHOICE = "choice|ef_source|"


def run(s1: tuple[str, ...] = (HUB,), s2: tuple[str, ...] = (HUB,),
        events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    store = mixed_store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL],
                               "recalculation": {"grid_regions": REGIONS, "vehicle_groups": [GROUP_ROAD]}},
                  "methodology_ef_sources": ef_accepted(s1, s2)}
    return EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, None, with_traces=True, line_decisions=events)


def lines(response: dict[str, Any], family: str) -> list[dict[str, Any]]:
    return [ln for ln in response["calculation_lines"] if ln["counts_toward"] == family]


def empty(line: dict[str, Any]) -> bool:
    return line["results"]["total_co2e_t"] is None and set(line["results"]["mass_t"].values()) == {None}


def test_mobile_reads_the_accepted_scope_1_source() -> None:
    on_2025, on_2024 = run(), run(s1=(HUB24,))
    assert on_2024["ef_sources_used"]["categories"]["mobile_combustion"][0]["id"] == HUB24
    cite = lines(on_2024, "mobile")[0]["trace"]["inputs"]["ef.CO2"]["recomputed"]["source"]
    assert "2024" in cite["dataset"]
    assert on_2025["ef_sources_used"]["categories"]["mobile_combustion"][0]["id"] == HUB


def test_mobile_is_empty_when_the_accepted_source_has_no_mobile_factor() -> None:
    response = run(s1=(CFR,))
    assert response["categories"]["mobile_combustion"] is None
    assert any(n["kind"] == "mobile" and "No mobile CO2 factor" in n["message"] for n in response["needs_input"])
    assert all(ln["results"] is None or ln["results"]["total_co2e_t"] in (None, 0) for ln in lines(response, "mobile"))


@pytest.mark.parametrize(("family", "category", "s1", "s2"), [
    ("mobile", "mobile_combustion", ("desnz_ghg_conversion_2026",), (HUB,)),
    ("purchased_energy", "purchased_electricity_location_based", (HUB,), (EGRID,)),
])
def test_an_accepted_source_that_is_not_loaded_leaves_the_figures_empty_with_why(
        family: str, category: str, s1: tuple[str, ...], s2: tuple[str, ...]) -> None:
    response = run(s1, s2)
    assert response["categories"][category] is None
    assert all(empty(ln) for ln in lines(response, family))
    assert "isn't available in Sustentra yet." in response["methodology_gate"]["categories"][category]["message"]
    assert "is used" not in json.dumps(response["ef_sources"]["open_items"])


@pytest.mark.parametrize(("family", "category", "scope"), [
    ("mobile", "mobile_combustion", "s1"),
    ("purchased_energy", "purchased_electricity_location_based", "s2"),
])
def test_with_two_accepted_sources_a_line_is_empty_until_one_is_picked_on_it(
        family: str, category: str, scope: str) -> None:
    accepted: dict[str, Any] = {scope: (HUB, HUB24)}
    waiting = run(**accepted)
    assert waiting["categories"][category] is None
    keys = [ln["key"] for ln in lines(waiting, family)]
    assert keys and all(empty(ln) for ln in lines(waiting, family))
    for line in lines(waiting, family):
        assert line["ef_source"]["id"] is None and "Choose one on the line" in line["ef_source"]["message"]
        pick = next(c for c in line["trace"]["choices"] if c["id"] == "ef_source")
        assert [o["id"] for o in pick["options"] if o["available"]] == [HUB, HUB24] and not pick["chosen"]
    picked = run(**accepted, events=[event(key, CHOICE, "edited", HUB24) for key in keys])
    assert picked["categories"][category] is not None
    assert picked["ef_sources_used"]["categories"][category][0]["id"] == HUB24
    for line in lines(picked, family):
        assert line["ef_source"]["id"] == HUB24 and line["results"]["total_co2e_t"] > 0
        assert [a["id"] for a in line["decisions"]["applied"]] == ["ef_source"]
    on_2024 = run(**{scope: (HUB24,)})
    assert picked["categories"][category]["total_co2e"] == pytest.approx(on_2024["categories"][category]["total_co2e"])


def test_a_pick_of_a_source_that_is_not_accepted_leaves_an_electricity_line_empty() -> None:
    key = lines(run(), "purchased_energy")[0]["key"]
    response = run(events=[event(key, CHOICE, "edited", HUB24)])
    line = next(ln for ln in response["calculation_lines"] if ln["key"] == key)
    assert empty(line) and "isn't an accepted source for Scope 2" in line["ef_source"]["message"]
    assert response["categories"]["purchased_electricity_location_based"] is None


def test_no_figure_of_a_response_is_ever_nan() -> None:
    for response in (run((), ()), run((HUB, HUB24), (HUB, HUB24)), run(("desnz_ghg_conversion_2026",), (EGRID,))):
        text = json.dumps(response, allow_nan=False)  # raises on NaN
        assert "nan t" not in text


def test_a_decision_on_a_line_with_no_source_is_still_taken() -> None:
    key = next(ln["key"] for ln in lines(run(), "stationary"))
    response = run(s1=(), events=[event(key, "input|hhv|recomputed", "edited", 0.11, "MMBtu/therm"),
                                  event(key, "choice|equation:CO2|", "edited", "eq_2")])
    line = next(ln for ln in response["calculation_lines"] if ln["key"] == key)
    assert empty(line)
    assert not [n for n in line["decisions"]["not_applied"] if "no number" in n.get("message", "")]
