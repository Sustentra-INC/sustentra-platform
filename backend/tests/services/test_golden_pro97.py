"""PRO-97 golden snapshots of the recalculation line scenarios (see ``pro97_golden_support``).

Two facilities on two grid regions, under no approach, Operational Control, Financial Control with a joint venture %
and Equity Share. Kansas City is at 100%; St Louis is a 40% joint venture; Chicago is at 0%.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import consolidation_basis as cb
from backend.app.services import calculation_lines as cl
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.tests import pro97_golden_support as golden
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.test_calculation_lines import GAS_STL, KC, STL, _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _diesel_purchase, _own

CHI = {"facilityId": "fac-chi3", "name": "Chicago Plant", "address": "300 Lake Street, Chicago, IL 60601"}
FACILITIES = [{**KC, "sharePct": 100}, {**STL, "sharePct": 40, "jointVenturePct": 40}, {**CHI, "sharePct": 0}]
REGIONS = {"Kansas City Plant": "NYUP", "St Louis Plant": "RFCE", "Chicago Plant": "RFCW"}
GROUP_ROAD = {"fuel": "Diesel Fuel", "vehicle_type": "Medium- and Heavy-Duty Vehicles", "factor_fuel_type": "Diesel",
              "on_road": True, "model_year": 2018, "distance": 10000, "distance_unit": "mi", "label": "Heavy trucks"}
GROUP_OFF = {"fuel": "Diesel Fuel", "vehicle_type": "Industrial/Commercial Equipment", "factor_fuel_type": "Diesel",
             "on_road": False, "fuel_quantity": 200, "fuel_unit": "gal", "label": "Forklifts"}


def _energy() -> FakeStore:
    store = FakeStore()
    store.add_document("GAS-KC-1", "CT-S1-FUELQTY", [_gas(30000)])
    store.add_document("GAS-KC-2", "CT-S1-FUELQTY", [_gas(35000, "2025-02-01", "2025-02-28")])
    store.add_document("GAS-STL", "CT-S1-FUELQTY", [_gas(500, plant="St Louis Plant")])
    store.add_document("GAS-CHI", "CT-S1-FUELQTY", [_gas(700, plant="Chicago Plant")])
    store.add_document("GAS-NOWHERE", "CT-S1-FUELQTY", [_gas(200, plant="Somewhere Else Ltd")])
    store.add_document("WOOD-STL", "CT-S1-FUELQTY", [{**_gas(100, plant="St Louis Plant", fuel="biomass"),
                                                      "activity_quantity": (100, "short_ton")}])
    store.add_document("E-KC", "CT-S2-ELEC", [_elec(1200, start="2025-01-01", end="2025-12-31")])
    store.add_document("E-STL", "CT-S2-ELEC", [_elec(800, plant="St Louis Plant", start="2025-01-01",
                                                     end="2025-12-31")])
    store.add_document("STEAM-STL", "CT-S2-THERMAL", [{
        "energy_type": ("steam", None), "activity_quantity": (500, "MMBtu"), "activity_unit": ("MMBtu", None),
        "facility_name": ("St Louis Plant", None), "service_period_start": ("2025-03-01", None),
        "service_period_end": ("2025-03-31", None), "account_number": ("S-1", None)}])
    store.add_document("REF-STL", "CT-S1-REFRSVC", [rec("R-410A", "2025-04-09", added=40, plant="St Louis Plant")])
    return store


def _mobile() -> FakeStore:
    store = FakeStore()
    store.add_document("FLEET", "CT-S1-MOBFUEL", [_diesel_purchase(600), _diesel_purchase(400, "2025-09-01")])
    return store


OWN_LINE = {"category": "stationary", "level2_label": "Propane", "anchor_kind": "facility", "anchor_id": "fac-kc01",
            "label": "Propane at Kansas City"}
PROPANE = "s1:stationary:propane:fac-kc01"

# name -> (store, settings, reviewer decisions)
SCENARIOS: dict[str, tuple[Any, dict[str, Any], dict[str, Any]]] = {
    "energy": (_energy, {"recalculation": {
        "grid_regions": REGIONS, "fuel_choices": {"stationary:biomass": "Wood and Wood Residuals"},
        "certificates": [{"label": "RECs", "mwh": 600}]}}, {}),
    "moved_and_reported": (_energy, {
        "evidenceLines": cl.normalize_evidence_lines([OWN_LINE]),
        "recalculation": {
            "grid_regions": REGIONS, "fuel_choices": {"stationary:biomass": "Wood and Wood Residuals"},
            "reported_lines": {PROPANE: 12, "s1:stationary:natural-gas:fac-kc01": 3300},
            "reported_activity": {PROPANE: {"quantity": 1000, "unit": "gal"}}}},
        {"GAS-STL": {"placements": [{"from": GAS_STL, "to": "s1:stationary:natural-gas:fac-kc01"}]}}),
    "one_vehicle_group": (_mobile, {"recalculation": {"vehicle_groups": [GROUP_ROAD]}}, {}),
    "two_vehicle_groups": (_mobile, {"recalculation": {"vehicle_groups": [GROUP_ROAD, GROUP_OFF]}},
                           {"FLEET": {"placements": [{"from": "supporting:unassigned",
                                                      "to": "s1:mobile:diesel-fuel:vg-heavy-trucks"}]}}),
}


def _engagement(settings: dict[str, Any], approach: str | None) -> dict[str, Any]:
    full = golden.with_chosen_shares({"facilities": FACILITIES, **settings}, approach)
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": full}
    if approach is not None:  # as ``consolidation_basis.load_basis`` attaches it
        engagement[cb.ATTACHED] = {"approach": approach, "entities": [], "mapping": {},
                                   "facility_shares": cb.facility_shares(full), "facility_jv": cb.joint_ventures(full),
                                   "control_shares": cb.control_shares(approach, full)}
    return engagement


@pytest.mark.parametrize(("short", "approach"), golden.APPROACHES)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_figures_are_unchanged(scenario: str, short: str, approach: str | None) -> None:
    build, settings, decisions = SCENARIOS[scenario]
    store = build()
    response = EngagementRecalculationService(store, store, store).recalculate(
        _engagement(settings, approach), _own, decisions)
    assert response["consolidation_approach"] == approach
    golden.check(f"{scenario}_{short}", golden.figures(response))


def test_open_items_flags_and_statuses_are_unchanged() -> None:
    build, settings, decisions = SCENARIOS["moved_and_reported"]
    store = build()
    response = EngagementRecalculationService(store, store, store).recalculate(
        _engagement(settings, "Equity Share"), _own, decisions)
    golden.check("moved_and_reported_equity_words", golden.words(response))


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_evidence_lines_are_unchanged(scenario: str) -> None:
    build, settings, decisions = SCENARIOS[scenario]
    store = build()
    tree = EvidenceTreeService(store, store, store).tree(_engagement(settings, None), _own, decisions)
    golden.check(f"{scenario}_tree", golden.tree_lines(tree))
