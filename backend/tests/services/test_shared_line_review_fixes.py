"""PRO-97 review of tasks 3 and 4: rules of a line holding several facilities' bills. Facilities as
``test_golden_pro97``: Kansas City 100%, St Louis a 40% joint venture, Chicago 0%."""

from __future__ import annotations

import pytest

from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_shared_line_shares import CHI, GAS, KC, POWER, STL, _line, _run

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
