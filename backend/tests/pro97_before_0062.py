"""PRO-97: existing engagements, one per kind of saved reviewer work, and what a user sees of each (the recalculation
and the whole Evidence tree). ``fixtures/pro97_before_0062.json`` holds what the code BEFORE the Company-wide default
(commit b835bfcf) showed for them; it was written by running ``python -m backend.tests.pro97_before_0062`` there and is
never rewritten from newer code."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.evidence_tree_service import EvidenceTreeService
from backend.tests import pro97_golden_support as golden
from backend.tests.services.calc_trace.test_calc_trace_decisions import event
from backend.tests.services.calc_trace.test_calc_trace_fugitive import rec
from backend.tests.services.test_calculation_lines import KC, STL, _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _diesel_purchase, _own

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pro97_before_0062.json"
CHI = {"facilityId": "fac-chi3", "name": "Chicago Plant", "address": "300 Lake Street, Chicago, IL 60601"}
GAS_KC = "s1:stationary:natural-gas:fac-kc01"
GAS_STL = "s1:stationary:natural-gas:fac-stl2"
ELEC_KC = "s2:purchased_energy:electricity:fac-kc01"
REF_STL = "s1:fugitive:r-410a:fac-stl2"
PROPANE_OWN = "s1:stationary:propane:fac-kc01"
GROUPS = [
    {"fuel": "Diesel Fuel", "vehicle_type": "Medium- and Heavy-Duty Vehicles", "factor_fuel_type": "Diesel",
     "on_road": True, "model_year": 2018, "distance": 10000, "distance_unit": "mi", "label": "Heavy trucks"},
    {"fuel": "Motor Gasoline", "vehicle_type": "Passenger Cars", "factor_fuel_type": "Gasoline",
     "on_road": True, "model_year": 2020, "distance": 4000, "distance_unit": "mi", "label": "Cars"}]


def _store(decision: str | None) -> FakeStore:
    store = FakeStore()
    for document_id, kind, record in (
            ("GAS-KC", "CT-S1-FUELQTY", _gas(30000)),
            ("GAS-STL", "CT-S1-FUELQTY", _gas(500, plant="St Louis Plant")),
            ("E-KC", "CT-S2-ELEC", _elec(1200, start="2025-01-01", end="2025-12-31")),
            ("REF-STL", "CT-S1-REFRSVC", rec("R-410A", "2025-04-09", added=40, plant="St Louis Plant"))):
        store.add_document(document_id, kind, [record], decision=decision)
    return store


def _cold_storage() -> FakeStore:
    """Three gas facilities, two electricity facilities, two vehicle groups, six refrigerant lines, most accepted."""

    store = FakeStore()
    plants = ("Kansas City Plant", "St Louis Plant", "Chicago Plant")
    for number, plant in enumerate(plants):
        store.add_document(f"GAS-{number}", "CT-S1-FUELQTY", [_gas(1000 + number, plant=plant)])
        for gas in ("R-410A", "R-404A"):
            store.add_document(f"REF-{gas}-{number}", "CT-S1-REFRSVC",
                               [rec(gas, "2025-04-09", added=10 + number, plant=plant)])
    store.add_document("GAS-FEB", "CT-S1-FUELQTY", [_gas(900, "2025-02-01", "2025-02-28")], decision=None)
    for number, plant in enumerate(plants[:2]):
        store.add_document(f"E-{number}", "CT-S2-ELEC",
                           [_elec(1200 + number, plant=plant, start="2025-01-01", end="2025-12-31")])
    store.add_document("FLEET-D", "CT-S1-MOBFUEL", [_diesel_purchase(600)])
    store.add_document("FLEET-G", "CT-S1-MOBFUEL", [{**_diesel_purchase(300), "fuel_type": ("gasoline", None)}])
    return store


def _ask(line_key: str) -> list[Any]:
    return ["ask-1", {"whatIsNeeded": "The March bill", "source": {"itemLabel": "Gas", "lineKey": line_key}}]


def _calc_line(line_key: str, stream: str, status: str, value: Any, unit: str | None = None) -> dict[str, Any]:
    return event(line_key, stream, status, value, unit)


# Each: documents, settings, document decisions, saved items (as the migration reads them), line decisions. Only the
# "accepted..." and "cold_storage" engagements have accepted values: in the others one kind of work stands alone.
def scenarios() -> dict[str, dict[str, Any]]:
    pick = _calc_line(ELEC_KC, "choice|ef_source|", "edited", "epa-hub-2025")
    override = _calc_line(GAS_KC, "input|activity.total|recomputed", "edited", 700000, "therm")
    moved = {"GAS-KC": {"documentId": "GAS-KC", "placements": [{"from": GAS_KC, "to": GAS_STL}]}}
    own = {"category": "stationary", "level2_label": "Propane", "anchor_kind": "facility", "anchor_id": "fac-kc01",
           "label": "Propane at Kansas City", "key": PROPANE_OWN, "level2": "propane"}

    def one(decision: str | None = None, **parts: Any) -> dict[str, Any]:
        return {"store": _store(decision), "settings": {"facilities": [KC, STL], **parts.pop("settings", {})},
                "decisions": {}, "work": [], "line_decisions": [], **parts}

    every = {"settings": {"recalculation": {"reported_lines": {GAS_KC: 3300}}, "evidenceLines": [own]},
             "decisions": {**moved, "REF-STL": {"documentId": "REF-STL", "facilityId": "fac-kc01"}},
             "work": [GAS_STL, ELEC_KC, _ask(GAS_STL), ["GAS-KC", moved["GAS-KC"]], [ELEC_KC, pick], [GAS_KC, override]],
             "line_decisions": [pick, override]}
    return {
        "accepted_with_every_kind": one("accepted", **every),
        "company_figure": one(settings={"recalculation": {"reported_lines": {GAS_KC: 3300}}}),
        "factor_source": one(line_decisions=[pick], work=[[ELEC_KC, pick]]),
        "line_decision": one(line_decisions=[override], work=[[GAS_KC, override]]),
        "sign_off": one(work=[GAS_STL]),
        "examination": one(work=[[f"calc_line:{REF_STL}", {"lineKey": REF_STL, "note": "Checked the log"}]]),
        "note": one(work=[ELEC_KC]),
        "finding": one(work=[["f-1", {"targetKey": GAS_KC, "description": "Meter swapped"}]]),
        "request": one(work=[_ask(GAS_STL)]),
        "user_line": one(settings={"evidenceLines": [own]}),
        "chosen_placement": one(decisions=moved, work=[["GAS-KC", moved["GAS-KC"]]]),
        "chosen_facility": one(decisions={"REF-STL": {"documentId": "REF-STL", "facilityId": "fac-kc01"}}),
        "accepted": one("accepted"),
        "no_work": one(),
        "cold_storage": {
            "store": _cold_storage(),
            "settings": {"facilities": [KC, STL, CHI], "recalculation": {"vehicle_groups": GROUPS,
                                                                         "reported_lines": {GAS_KC: 5300}}},
            "decisions": {}, "work": [GAS_KC, _ask(GAS_STL)], "line_decisions": [pick]},
    }


def snapshot(scenario: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    store = scenario["store"]
    engagement = {"id": "ENG-1", "reporting_period_start": "2025-01-01", "reporting_period_end": "2025-12-31",
                  "settings": settings if settings is not None else scenario["settings"]}
    response = EngagementRecalculationService(store, store, store).recalculate(
        engagement, _own, scenario["decisions"], line_decisions=scenario["line_decisions"])
    tree = EvidenceTreeService(store, store, store).tree(engagement, _own, scenario["decisions"])
    text = json.dumps({"figures": golden.figures(response), "words": golden.words(response), "tree": tree},
                      default=str, sort_keys=True)
    return json.loads(text)


def write() -> None:
    found = {name: snapshot(scenario) for name, scenario in scenarios().items()}
    FIXTURE.write_text(json.dumps(found, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
