"""PRO-116: no default emission factor source. Mobile reads the accepted Scope 1 source, a source that is not loaded or
lacks the factor leaves the figures empty (never another source's), and with several accepted sources a line stays empty
until the reviewer picks one of them on it."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services import calculation_lines as cl
from backend.app.services import share_totals
from backend.tests.methodology_gate_support import HUB, ef_accepted
from backend.tests.services.calc_trace.recalc_scenarios import GROUP_ROAD, REGIONS, mixed_store
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.test_calculation_lines import KC, STL
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _diesel_purchase, _own
from backend.tests.services.share_basis import move_typed_shares
from backend.tests.services.test_thermal import _thermal

HUB24, CFR, EGRID = "epa_ghg_hub_2024", "epa_40cfr98_subpart_c", "egrid_2023"
CHOICE = "choice|ef_source|"


def run(s1: tuple[str, ...] = (HUB,), s2: tuple[str, ...] = (HUB,), events: list[dict[str, Any]] | None = None,
        store: FakeStore | None = None, groups: list[dict[str, Any]] | None = None,
        shares: dict[str, float] | None = None, proposal: Any = None,
        documents: dict[str, Any] | None = None) -> dict[str, Any]:
    store = store or mixed_store()
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": {"facilities": [KC, STL],
                               "recalculation": {"grid_regions": REGIONS, "vehicle_groups": groups or [GROUP_ROAD],
                                                 **({"consolidated_shares": shares} if shares else {})}},
                  "methodology_ef_sources": ef_accepted(s1, s2)}
    return EngagementRecalculationService(store, store, store).recalculate(
        move_typed_shares(engagement), _own, documents, with_traces=True, line_decisions=events, proposal=proposal)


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
    assert all(ln["results"] is None or ln["results"]["total_co2e_t"] is None for ln in lines(response, "mobile"))


@pytest.mark.parametrize(("family", "category", "s1", "s2"), [
    ("mobile", "mobile_combustion", ("desnz_ghg_conversion_2026",), (HUB,)),
    ("purchased_energy", "purchased_electricity_location_based", (HUB,), ("desnz_ghg_conversion_2026",)),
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


@pytest.mark.parametrize("category", [
    "purchased_electricity_location_based", "purchased_electricity_market_based",
    "purchased_steam_location_based", "purchased_steam_market_based",
])
def test_every_scope_2_category_waiting_for_a_pick_says_so(category: str) -> None:
    store = mixed_store()
    store.add_document("STEAM", "CT-S2-THERMAL",
                       [_thermal("steam", 1250, "MMBtu", KC["name"], "2025-01-01", "2025-12-31")])
    response = run(s2=(HUB, HUB24), store=store)
    gated = response["methodology_gate"]["categories"][category]
    assert response["categories"][category] is None
    assert "Choose one on the line" in gated["message"] and "Awaiting Accept" not in gated["message"]


def test_the_options_list_the_accepted_loaded_sources_and_a_stationary_lines_own() -> None:
    def ids(response: dict[str, Any]) -> list[str]:
        return [o["id"] for o in response["ef_sources"]["options"]]

    assert ids(run((), ())) == []
    assert ids(run((), (HUB24,))) == [HUB24]
    assert ids(run((HUB,), ("desnz_ghg_conversion_2026",))) == [HUB, HUB24, CFR]  # PRO-162: once Scope 1 has one


def test_a_facility_whose_lines_pick_different_sources_says_why() -> None:
    store = mixed_store()
    service = EngagementRecalculationService(store, store, store)
    service._ef_problems = {}  # noqa: SLF001 - set at the start of a recalculation
    assert service._one_source({HUB, HUB24}, "purchased_electricity", "Kansas City Plant") == ""  # noqa: SLF001
    assert "Pick the same source on each" in service._ef_problems[("purchased_electricity", "Kansas City Plant")]  # noqa: SLF001


def _two_fleet_groups() -> tuple[list[dict[str, Any]], list[str]]:
    groups = [{**GROUP_ROAD, "group_id": "vg-one", "label": "One", "distance": 1000},
              {**GROUP_ROAD, "group_id": "vg-two", "label": "Two", "distance": 3000}]
    return groups, ["s1:mobile:diesel-fuel:vg-one", "s1:mobile:diesel-fuel:vg-two"]


def test_two_vehicle_groups_of_one_fuel_on_two_sources_count_once_each() -> None:
    groups, keys = _two_fleet_groups()
    store = mixed_store()
    store.documents = [d for d in store.documents if d["document_id"] != "FLEET"]
    placed = {}
    for name, gallons, key in (("FLEET-ONE", 600, keys[0]), ("FLEET-TWO", 400, keys[1])):
        store.add_document(name, "CT-S1-MOBFUEL", [_diesel_purchase(gallons)])
        placed[name] = {"placements": [{"from": cl.ALL_PLACES, "to": key}]}
    picks = [event(keys[0], CHOICE, "edited", HUB), event(keys[1], CHOICE, "edited", HUB24)]
    picked = run(s1=(HUB, HUB24), groups=groups, store=store, documents=placed, events=picks)
    category = picked["categories"]["mobile_combustion"]
    assert category is not None
    # CH4 and N2O: each group once, never once per source; the lines and the category agree
    by_line = lines(picked, "mobile")
    assert [ln["key"] for ln in by_line] == keys
    for gas in ("CO2", "CH4", "N2O"):
        assert category["total_mass_t"][gas] == pytest.approx(sum(ln["results"]["mass_t"][gas] for ln in by_line))


def test_two_lines_of_one_fuel_on_two_sources_still_take_the_consolidated_share() -> None:
    store = mixed_store()
    stationary = [ln["key"] for ln in lines(run(store=store), "stationary")]
    assert len(stationary) == 2
    events = [event(stationary[0], CHOICE, "edited", HUB), event(stationary[1], CHOICE, "edited", HUB24)]
    response = run((HUB, HUB24), store=mixed_store(), events=events, shares={"fac-kc01": 60.0})
    assert not [n for n in response["needs_input"] if n["kind"] == "consolidated_share" and "stationary" in n["key"]]
    assert response["categories"]["stationary_combustion"]["total_co2e"] == pytest.approx(
        sum(ln["results"]["total_co2e_t"] for ln in lines(response, "stationary")))


SHARE = {"fac-kc01": 60.0}


def share_items(response: dict[str, Any]) -> list[str]:
    return [n["key"] for n in response["needs_input"] if n["kind"] == "consolidated_share"]


@pytest.mark.parametrize(("s1", "s2", "pin"), [
    ((), (), None),  # nothing accepted
    ((HUB, HUB24), (HUB,), None),  # Scope 1 lines unpicked
    ((HUB,), (HUB, HUB24), None),  # Scope 2 lines unpicked
    ((HUB,), (HUB,), HUB24),  # a pin to a source that is not accepted
])
def test_a_share_below_100_raises_no_item_while_the_figures_are_unknown(s1: tuple[str, ...], s2: tuple[str, ...],
                                                                       pin: str | None) -> None:
    events = None
    if pin:
        keys = [ln["key"] for ln in lines(run(), "stationary")]
        events = [event(keys[0], CHOICE, "edited", pin)]
    response = run(s1, s2, events=events, shares=SHARE)
    assert share_items(response) == []


def test_a_share_below_100_is_applied_once_every_source_is_known() -> None:
    category = run(shares=SHARE)["categories"]["stationary_combustion"]
    assert category["total_co2e"] < run()["categories"]["stationary_combustion"]["total_co2e"]


def test_lines_that_do_not_add_up_to_their_category_still_raise_the_share_item(
        monkeypatch: pytest.MonkeyPatch) -> None:
    real = share_totals._gather  # noqa: SLF001

    def short(*args: Any) -> Any:
        grouped = real(*args)
        return grouped and {k: [(ln, {g: m / 2 for g, m in mass.items()}, bio) for ln, mass, bio in parts]
                            for k, parts in grouped.items()}

    monkeypatch.setattr(share_totals, "_gather", short)
    assert "consolidated_share:stationary" in share_items(run(shares=SHARE))
