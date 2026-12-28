"""PRO-97 review of tasks 3 and 4: rules of a line holding several facilities' bills. Facilities as
``test_golden_pro97``: Kansas City 100%, St Louis a 40% joint venture, Chicago 0%."""

from __future__ import annotations

import pytest

from backend.app.services import line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_shared_line_shares import CHI, COOLANT, GAS, KC, PLAN, POWER, STL, _line, _run

EQUITY = "Equity Share"
SITES = [{k: v for k, v in f.items() if k != "address"} for f in world.FACILITIES]  # no ZIP code to find a region by


def _bills(*rows: tuple[str, float, str, str]) -> FakeStore:
    """(document, quantity, unit, plant) per gas (``G``), electricity (``E``) or refrigerant (``R``) bill."""

    store = FakeStore()
    for document, quantity, unit, plant in rows:
        if document.startswith("G"):
            bill = {**_gas(quantity, plant=plant), "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}
            store.add_document(document, "CT-S1-FUELQTY", [bill])
        elif document.startswith("E"):
            bill = {**_elec(quantity, plant=plant, start="2025-01-01", end="2025-12-31"),
                    "activity_quantity": (quantity, unit), "activity_unit": (unit, None)}
            store.add_document(document, "CT-S2-ELEC", [bill])
        else:
            store.add_document(document, "CT-S1-REFRSVC", [rec("R-410A", "2025-04-09", added=quantity, plant=plant)])
    return store


@pytest.mark.parametrize(("key", "rows", "expected"), [
    (GAS, (("G1", 1000, "therm", KC), ("G2", 100, "MMBtu", STL)), 70.0),
    (POWER, (("E1", 100000, "kWh", KC), ("E2", 100, "MWh", STL)), 70.0),
])
def test_bills_in_different_units_weigh_by_the_quantity_they_hold(key: str, rows: tuple, expected: float) -> None:
    line = _line(_run(EQUITY, store=_bills(*rows), regions={KC: "NYUP", STL: "NYUP"}), key)
    assert line["consolidated_share_pct"] == pytest.approx(expected, rel=1e-9)


def test_one_bill_at_0_percent_does_not_mark_the_line_outside_the_boundary() -> None:
    line = _line(_run(EQUITY, store=_bills(("G1", 100, "MMBtu", KC), ("G2", 100, "MMBtu", CHI))), GAS)
    assert "outside_consolidation_boundary" not in line["flags"] and not line["excluded_from_boundary"]
    assert line["consolidated_share_pct"] == pytest.approx(50.0)


@pytest.mark.parametrize("plants", [(KC, STL), (KC, KC)])
def test_a_bill_whose_facility_has_no_share_leaves_the_line_incomplete(plants: tuple[str, str]) -> None:
    facilities = [{**f, "sharePct": None} if f["name"] == STL else f for f in world.FACILITIES]
    line = _line(_run(EQUITY, store=_bills(("G1", 100, "MMBtu", plants[0]), ("G2", 100, "MMBtu", plants[1])),
                      facilities=facilities), GAS)
    lacking = STL in plants
    assert ("consolidated_share_unmapped" in line["flags"]) is lacking
    assert lacking is False or line["inputs_incomplete"] is True


ALL_THREE = (("E1", 1200, "MWh", KC), ("E2", 800, "MWh", STL), ("E3", 90, "MWh", CHI))


def test_a_held_electricity_line_has_no_share_and_counts_nothing() -> None:
    response = _run(EQUITY, store=_bills(*ALL_THREE), regions={KC: "NYUP", CHI: "RFCW"}, facilities=SITES)
    line = _line(response, POWER)
    assert line["results"] is None and line["consolidated_share_pct"] is None
    assert response["categories"]["purchased_electricity_location_based"] is None
    assert response["scope_totals"]["scope2_location"] is None


@pytest.mark.parametrize("approach", [EQUITY, "Operational Control", "Financial Control"])
def test_a_0_percent_facility_with_no_grid_region_empties_nothing(approach: str) -> None:
    facilities = [{**f, "sharePct": 0} if f["name"] == CHI else f for f in SITES]
    with_region = _run(approach, store=_bills(*ALL_THREE), facilities=facilities)
    without = _run(approach, store=_bills(*ALL_THREE), facilities=facilities,
                   regions={KC: "NYUP", STL: "RFCE"})
    assert _line(without, POWER)["results"]["total_co2e_t"] > 0
    for scope in ("scope2_location", "scope2_market"):
        assert without["scope_totals"][scope]["total_co2e"] == pytest.approx(
            with_region["scope_totals"][scope]["total_co2e"], rel=1e-12)
    assert not [n for n in without["needs_input"] if n["kind"] == "grid_region"]


def test_an_edit_moves_the_later_runs_rows_and_their_trace() -> None:
    store = _bills(*ALL_THREE[:2])
    before = _line(_run(EQUITY, store=store, with_traces=True), POWER)
    row = next(r["id"] for r in before["trace"]["inputs"]["activity.total"]["rows"] if r["id"].startswith("E2/"))
    edit = event(POWER, f"input|activity.total/{row}|recomputed", "edited", 1600, "MWh")
    after = _line(_run(EQUITY, store=store, line_decisions=[edit], with_traces=True), POWER)
    was = [r["mass_t"] for r in before["step3"]["gases"] if r["gas"] == "CO2"]
    now = [r["mass_t"] for r in after["step3"]["gases"] if r["gas"] == "CO2"]
    assert now == pytest.approx([was[0], was[1] * 2], rel=1e-9)
    later = [b for s in after["trace"]["steps"] for b in s["blocks"] if b["id"] == "emissions.CO2#2"]
    assert later[0]["recomputed"]["result"]["value"] == pytest.approx(now[1], rel=1e-9)


def test_a_refused_change_says_what_to_do_instead() -> None:
    store = _bills(*ALL_THREE[:2])
    edit = event(POWER, "input|activity.total|recomputed", "edited", 1, "MWh")
    [refused] = _line(_run(None, store=store, line_decisions=[edit]), POWER)["decisions"]["not_applied"]
    assert "grid" in refused["message"] and "fuels or units" not in refused["message"]


def test_certificates_are_spread_over_a_0_percent_facility_with_no_region_too() -> None:
    def market(regions: dict[str, str]) -> float:
        store = _bills(("E1", 1000, "MWh", KC), ("E2", 2000, "MWh", STL), ("E3", 500, "MWh", CHI))
        settings = {"facilities": SITES, line_plan.SETTINGS_KEY: PLAN, "recalculation": {
            "grid_regions": regions, "certificates": [{"label": "RECs", "mwh": 950}]}}
        moves = {d["document_id"]: {"placements": [{"from": "supporting:unassigned", "to": POWER}]}
                 for d in store.documents}
        response = EngagementRecalculationService(store, store, store).recalculate(
            world._engagement(settings, EQUITY), _own, moves)
        assert not [n for n in response["needs_input"] if n["kind"] == "grid_region"]
        return response["scope_totals"]["scope2_market"]["total_co2e"]

    with_region = market({KC: "NYUP", STL: "RFCE", CHI: "RFCW"})
    assert market({KC: "NYUP", STL: "RFCE"}) == pytest.approx(with_region, rel=1e-12)


def test_a_facility_with_no_share_and_no_region_is_not_taken_for_a_0_percent_one() -> None:
    facilities = [{**f, "sharePct": None} if f["name"] == CHI else f for f in SITES]
    response = _run(EQUITY, store=_bills(*ALL_THREE), regions={KC: "NYUP", STL: "RFCE"}, facilities=facilities)
    assert [n["key"] for n in response["needs_input"] if n["kind"] == "grid_region"] == ["fac-chi3"]  # PRO-121: by id
    assert response["scope_totals"]["scope2_location"] is None


def test_refrigerant_in_other_units_and_recovered_refrigerant_weigh_the_share() -> None:
    store = FakeStore()
    store.add_document("R1", "CT-S1-REFRSVC", [rec("R-410A", "2025-04-09", added=100, plant=KC)])
    pounds = _line(_run(EQUITY, store=store), COOLANT)["consolidated_share_pct"]
    assert pounds == pytest.approx(100.0)
    kilos = rec("R-410A", "2025-05-09", added=60, plant=STL, unit="kg")
    store.add_document("R2", "CT-S1-REFRSVC", [kilos])
    weight = 60 * 2.20462262185
    assert _line(_run(EQUITY, store=store), COOLANT)["consolidated_share_pct"] == pytest.approx(
        (100 * 100 + weight * 40) / (100 + weight), abs=1e-6)
    store.add_document("R3", "CT-S1-REFRSVC", [rec("R-410A", "2025-06-09", "disposal", plant=STL, recovered=30,
                                                   capacity=30)])
    line = _line(_run(EQUITY, store=store), COOLANT)
    every = _line(_run(None, store=store), COOLANT)
    assert line["consolidated_share_pct"] == pytest.approx(
        line["results"]["total_co2e_t"] / every["results"]["total_co2e_t"] * 100, rel=1e-9)


def test_a_changed_kwh_record_is_converted_and_the_traces_share_follows() -> None:
    store = _bills(("E1", 1000, "MWh", KC), ("E2", 800000, "kWh", STL))
    regions = {KC: "NYUP", STL: "NYUP"}
    before = _line(_run(EQUITY, store=store, regions=regions, with_traces=True), POWER)
    row = next(r for r in before["trace"]["inputs"]["activity.total"]["rows"] if r["id"].startswith("E2/"))
    unit = row["recomputed"]["unit"]
    value = 2_400_000 if unit == "kWh" else 2400
    edit = event(POWER, f"input|activity.total/{row['id']}|recomputed", "edited", value, unit)
    after = _line(_run(EQUITY, store=store, regions=regions, line_decisions=[edit], with_traces=True), POWER)
    assert after["decisions"]["not_applied"] == []
    assert after["step2"]["result"]["quantity"] == pytest.approx(3400)
    pct = (1000 * 100 + 2400 * 40) / 3400
    assert after["consolidated_share_pct"] == pytest.approx(pct)
    total = next(b for s in after["trace"]["steps"] for b in s["blocks"] if b["id"] == "results.total")
    assert total["recomputed"]["terms"][1]["operand"]["value"] == pytest.approx(pct / 100)
    assert total["recomputed"]["result"]["value"] == pytest.approx(after["results"]["total_co2e_t"], rel=1e-9)


@pytest.mark.parametrize("certificates", [[], [{"label": "RECs", "mwh": 950}]])
def test_a_negative_0_percent_facility_with_no_region_is_an_open_item_not_a_crash(certificates: list) -> None:
    store = _bills(("E1", 1000, "MWh", KC), ("E2", 2000, "MWh", STL), ("E3", -5000, "MWh", CHI))
    settings = {"facilities": SITES, line_plan.SETTINGS_KEY: PLAN, "recalculation": {
        "grid_regions": {KC: "NYUP", STL: "RFCE"}, "certificates": certificates}}
    moves = {d["document_id"]: {"placements": [{"from": "supporting:unassigned", "to": POWER}]}
             for d in store.documents}
    response = EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, EQUITY), _own, moves)
    assert [n["kind"] for n in response["needs_input"] if n.get("category") == "purchased_electricity"
            and n["kind"] == "negative_activity_total"] == ["negative_activity_total"]
    assert response["scope_totals"]["scope2_market"] is None and response["scope_totals"]["scope1"] is None
