"""PRO-97: every vehicle line takes each record's own vehicle data, whoever made it; only a line that was there before
0062 keeps its figure. Moving a document between lines of equal share never changes a scope total. Fictional data."""

from __future__ import annotations

import random
from typing import Any

import pytest

from backend.app.services import calculation_lines as cl
from backend.app.services import line_plan
from backend.app.services.engagement_recalculation_service import EngagementRecalculationService
from backend.app.services.lines_before_0062 import levels_of_work
from backend.tests.services import test_golden_pro97 as world
from backend.tests.services.test_calculation_lines import _elec, _gas
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_line_plan import _entry, _plan
from backend.tests.services.test_vehicle_data import FACILITY_ID, PLANTS, REF, _record

FLEET = {"T1": ("kc", 100), "T2": ("stl", 300)}
KINDS = ("company", "suggested", "reviewer", "named")
TOTAL = 4.130750  # t CO2e of the fleet on the Company-wide line, CH4 and N2O included
LEVEL = "mobile:diesel-fuel"


def _fleet_store(fleet: dict[str, tuple[str, int]] = FLEET) -> FakeStore:
    store = FakeStore()
    for document, (plant, gallons) in fleet.items():
        store.add_document(document, "CT-S1-MOBFUEL",
                           [_record("d", plant, gallons, "Medium- and Heavy-Duty Vehicles", 2018, gallons * 10, "mi")])
    return store


def _user(plant: str | None, name: str | None = None) -> dict[str, Any]:
    kind, anchor = ("facility", FACILITY_ID[plant]) if plant else ("custom", cl.user_anchor_id(str(name)))
    return {"category": "mobile", "level2": "diesel-fuel", "level2_label": "Diesel Fuel", "anchor_kind": kind,
            "anchor_id": anchor, "label": PLANTS[plant] if plant else name}


def _key(kind: str, plant: str) -> str:
    anchor = {"company": "company", "suggested": FACILITY_ID[plant], "reviewer": FACILITY_ID[plant],
              "named": cl.user_anchor_id(f"Yard {plant}")}[kind]
    return f"s1:mobile:diesel-fuel:{anchor}"


def _move(to: str, level: str, plant: str) -> dict[str, Any]:
    """A move from wherever the document is by default."""

    return {"placements": [{"from": source, "to": to} for source in
                           ("supporting:unassigned", f"{level}:company", f"{level}:{FACILITY_ID[plant]}")
                           if source != to]}


def _arrange(where: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(settings, moves) with each document on the line of its kind."""

    settings: dict[str, Any] = {}
    lines, moves = {}, {}
    suggested = "suggested" in where.values()
    if suggested:  # a split Level 2 has no Company-wide line
        settings[line_plan.SETTINGS_KEY] = _plan(mobile__diesel_fuel=[
            _entry("facility", FACILITY_ID[p], PLANTS[p]) for p in ("kc", "stl")])
    for document, kind in where.items():
        plant = FLEET[document][0]
        if kind == "reviewer":
            lines[plant] = _user(plant)
        if kind == "named":
            lines[f"n{plant}"] = _user(None, f"Yard {plant}")
        moves[document] = _move(_key(kind, plant), "s1:mobile:diesel-fuel", plant)
    if lines:
        settings["evidenceLines"] = list(lines.values())
    return settings, moves


def _run(store: FakeStore, settings: dict[str, Any], moves: dict[str, Any] | None = None) -> dict[str, Any]:
    return EngagementRecalculationService(store, store, store).recalculate(
        world._engagement(settings, None), _own, moves or {}, with_traces=True)


def _scopes(response: dict[str, Any]) -> dict[str, float]:
    return {f"{scope}.{gas}": mass for scope, part in response["scope_totals"].items() if part
            for gas, mass in [("co2e", part["total_co2e"]), *part["mass_t"].items()]}


def _default_move(where: dict[str, str]) -> dict[str, Any]:
    """With no move a document is on its plan line, else the Company-wide line."""

    settings, moves = _arrange(where)
    suggested = line_plan.SETTINGS_KEY in settings
    return {d: m for d, m in moves.items()
            if not (where[d] == ("suggested" if suggested else "company"))}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("half", [False, True])
def test_every_kind_of_line_gives_the_same_total(kind: str, half: bool) -> None:
    stays = "suggested" if kind == "suggested" else "company"
    where = {"T1": stays if half else kind, "T2": kind}
    settings, _ = _arrange(where)
    result = _run(_fleet_store(), settings, _default_move(where))
    assert result["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(TOTAL, abs=5e-5)
    assert result["categories"]["mobile_combustion"]["total_mass_t"]["CH4"] > 0
    assert not [i for i in result["needs_input"] if i["kind"] == "vehicle_data"]
    assert not any("ch4_n2o_need_vehicle_groups" in ln["flags"] for ln in result["calculation_lines"])


def _old(where: dict[str, str], *old: str) -> dict[str, Any]:
    settings, _ = _arrange(where)
    return {**settings, "linesBefore0062": [LEVEL, *(f"line:{_key(kind, plant)}" for kind, plant in
                                                     (o.split(".") for o in old))]}


def _messages(result: dict[str, Any]) -> list[str]:
    return [i["message"] for i in result["needs_input"] if i["kind"] == "vehicle_data"]


@pytest.mark.parametrize("kind", ["suggested", "reviewer", "named"])
def test_a_line_from_before_keeps_no_ch4_and_n2o_and_says_so(kind: str) -> None:
    where = {"T1": kind, "T2": kind}
    settings = _old(where, f"{kind}.kc", f"{kind}.stl")
    moves = _arrange(where)[1]
    result = _run(_fleet_store(), settings, moves)
    assert result["categories"]["mobile_combustion"]["total_mass_t"]["CH4"] is None
    assert result["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(4.084, abs=5e-3)
    [message] = _messages(result)
    assert message.startswith("Diesel Fuel: 2 records have no CH₄ or N₂O in the total.")
    assert "Add to each" not in message and "Setup" not in message and "vehicle group" not in message
    assert not any("ch4_n2o_need_vehicle_groups" in ln["flags"] for ln in result["calculation_lines"])
    assert all(ln["inputs_incomplete"] for ln in result["calculation_lines"] if ln["results"]["total_co2e_t"])


def test_a_document_moved_off_an_old_line_takes_its_own_data_and_one_moved_onto_it_does_not() -> None:
    where = {"T1": "reviewer", "T2": "named"}  # T1 on the old line, T2 on a line made now
    settings = _old(where, "reviewer.kc")
    result = _run(_fleet_store(), settings, _arrange(where)[1])
    by_key = {ln["key"]: ln for ln in result["calculation_lines"]}
    assert by_key[_key("reviewer", "kc")]["results"]["mass_t"]["CH4"] is None
    assert by_key[_key("named", "stl")]["results"]["mass_t"]["CH4"] > 0
    [message] = _messages(result)
    assert message.startswith("Diesel Fuel: 1 record has no CH₄ or N₂O in the total.")
    on_new = {"T1": "named", "T2": "named"}  # moved off: its own data again
    off = _run(_fleet_store(), _old(on_new, "reviewer.kc"), _arrange(on_new)[1])
    assert off["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(TOTAL, abs=5e-5) and not _messages(off)


def test_the_migration_names_the_vehicle_lines_that_were_there() -> None:
    store = _fleet_store()
    line = _user("kc")  # as stored: with its key
    settings = {"evidenceLines": [{**line, "key": _key("reviewer", "kc")}], "facilities": world.FACILITIES,
                **_arrange({"T2": "suggested"})[0]}
    documents = [(d, store.results[d["document_id"]], [], None) for d in store.documents]
    kept = levels_of_work(settings, [], documents, REF, with_lines=True)
    assert LEVEL in kept
    assert {f"line:{_key('reviewer', 'kc')}", f"line:{_key('suggested', 'stl')}"} <= set(kept)
    assert not any("company" in entry for entry in kept)


# --- moving a document never changes a scope total when shares are equal ----------------------------------------
STREAMS = {
    "diesel": ("CT-S1-MOBFUEL", "mobile", "diesel-fuel", "Diesel Fuel", "mobile", "s1",
               lambda pick, plant: _record("d", plant, pick.choice([50, 100, 300]), pick.choice(
                   ["Medium- and Heavy-Duty Vehicles", "Passenger Cars", None]), 2018, pick.choice([500, 900]), "mi")),
    "gas": ("CT-S1-FUELQTY", "stationary", "natural-gas", "Natural Gas", "stationary", "s1",
            lambda pick, plant: _gas(pick.choice([10, 100, 250]), plant=PLANTS[plant])),
    "power": ("CT-S2-ELEC", "purchased_energy", "electricity", "Electricity", "purchased_energy", "s2",
              lambda pick, plant: _elec(pick.choice([10, 100, 250]), plant=PLANTS[plant])),
}


@pytest.mark.parametrize("stream", STREAMS)
@pytest.mark.parametrize("seed", range(12))
def test_moving_documents_never_changes_a_scope_total(stream: str, seed: int) -> None:
    pick = random.Random(f"{stream}{seed}")
    type_id, category, level2, label, _, scope, make = STREAMS[stream]
    store, plants = FakeStore(), {}
    for number in range(pick.randint(2, 4)):
        document = f"D{number}"
        plants[document] = pick.choice(["kc", "stl"] if stream != "power" else ["kc"])
        store.add_document(document, type_id, [make(pick, plants[document])])
    lines = [{"category": category, "level2": level2, "level2_label": label, "anchor_kind": kind,
              "anchor_id": anchor, "label": name}
             for kind, anchor, name in [("facility", FACILITY_ID["kc"], PLANTS["kc"]),
                                        ("facility", FACILITY_ID["stl"], PLANTS["stl"]),
                                        ("custom", cl.user_anchor_id("Yard"), "Yard")]]
    targets = [f"{scope}:{category}:{level2}:{ln['anchor_id']}" for ln in lines] + [f"{scope}:{category}:{level2}:company"]
    settings = {"evidenceLines": lines}
    first = _scopes(_run(store, settings))
    moves: dict[str, Any] = {}
    for step in range(8):
        document = pick.choice(sorted(plants))
        to = pick.choice(targets)
        moves[document] = _move(to, f"{scope}:{category}:{level2}", plants[document])
        response = _run(store, settings, moves)
        on = [ln["key"] for ln in response["calculation_lines"] if ln["results"]["total_co2e_t"]]
        assert to in on, (step, to, on)
        assert _scopes(response) == pytest.approx(first, rel=1e-9), (step, document, to)


def test_a_line_made_now_beside_a_setup_group_takes_its_records_own_data() -> None:
    group = {k: v for k, v in world.GROUP_OFF.items() if k not in ("fuel_quantity", "fuel_unit")}
    settings, moves = _arrange({"T1": "reviewer", "T2": "reviewer"})
    moves = {d: {"placements": [{"from": f"s1:mobile:diesel-fuel:{g}", "to": m["placements"][0]["to"]}
                                for g in ("vg-forklifts", "vg-vans", cl.vehicle_group_anchors([group])[0][0])]}
             for d, m in moves.items()}
    result = _run(_fleet_store(), {**settings, "recalculation": {"vehicle_groups": [group]}}, moves)
    assert result["scope_totals"]["scope1"]["total_co2e"] == pytest.approx(TOTAL, abs=5e-5)
    assert any("not used" in i["message"] for i in result["needs_input"] if i["kind"] == "vehicle_group")
