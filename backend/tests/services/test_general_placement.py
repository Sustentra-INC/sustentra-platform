"""BE-15h: a bill whose category is known but whose exact line is not goes to that category's General folder.

Placement only: General feeds no calculation, so no total moves. A locked category (BE-14) is never filed into.
"""

from __future__ import annotations

import pytest

from backend.app.services import calculation_lines as cl
from backend.tests.services.test_calculation_lines import GAS_KC, GAS_STL, _engagement, _gas, _lines_with_docs, _tree
from backend.tests.services.test_engagement_recalculation_service import FakeStore, _own
from backend.tests.services.test_recalculation_lines import _service

UNKNOWN_SITE = "Unknown Site"  # names no Setup facility


def _category(tree: dict, key: str) -> dict:
    return next(c for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"] if c["category"] == key)


def _general(tree: dict, key: str) -> list[tuple[str, list[str], str]]:
    return [(d["document_id"], d["flags"], d["placement_from"]) for d in _category(tree, key)["general"]["documents"]]


def _unassigned(tree: dict) -> list[tuple[str, list[str]]]:
    return [(d["document_id"], d["flags"]) for d in tree["blocks"]["supporting"]["unassigned"]]


def _store() -> FakeStore:
    store = FakeStore()
    store.add_document("LINE", "CT-S1-FUELQTY", [_gas()])  # fuel and facility known: a line
    store.add_document("NOFAC", "CT-S1-FUELQTY", [_gas(plant=UNKNOWN_SITE)])  # fuel known, facility not
    store.add_document("BIO", "CT-S1-FUELQTY", [_gas(fuel="Bagasse", plant=UNKNOWN_SITE)])  # biogenic fuel, no facility
    store.add_document("NONE", "CT-S1-PROCACT", [{"production_quantity": (9, "t")}])  # no category at all
    return store


def test_each_level_goes_to_the_deepest_place_known() -> None:
    tree = _tree(_store())
    assert _lines_with_docs(tree) == {GAS_KC: ["LINE"]}  # the full line: as before
    assert _general(tree, "stationary") == [("NOFAC", ["placed_by_category"], "stationary:general")]
    assert _general(tree, "biogenic") == [("BIO", ["placed_by_category"], "biogenic:general")]
    assert _unassigned(tree) == [("NONE", [])]  # nothing known: unassigned, as before
    assert _category(tree, "stationary")["general"]["feedsCalculation"] is False


def test_document_slots_levels_without_the_tree() -> None:
    full = cl.RecordPlacement("stationary", "natural-gas", "Natural Gas", "facility", "fac-kc01")
    partial = cl.RecordPlacement("mobile")  # category from the document type; nothing else
    slots = cl.document_slots("CT-S1-FUELQTY", [full, partial, cl.RecordPlacement(None)])
    assert [(s.target, sorted(s.records), s.flags) for s in slots] == [
        (GAS_KC, [0], []), ("mobile:general", [1], ["placed_by_category"]), (cl.SUPPORTING_UNASSIGNED, [2], [])]


def test_a_locked_category_is_never_filed_into_and_says_why() -> None:
    tree = _tree(_store(), enabledCategories=["mobile", "biogenic", "purchased_energy"])  # stationary locked
    assert _general(tree, "stationary") == []
    assert ("NOFAC", ["category_locked"]) in _unassigned(tree)
    assert _general(tree, "biogenic") == [("BIO", ["placed_by_category"], "biogenic:general")]  # others unaffected
    unlocked = cl.document_slots("CT-S1-FUELQTY", [cl.RecordPlacement("stationary")], frozenset({"stationary"}))
    assert [(s.target, s.flags) for s in unlocked] == [(cl.SUPPORTING_UNASSIGNED, ["category_locked"])]


def test_a_reread_that_finds_the_facility_refines_general_onto_the_line() -> None:
    store = FakeStore()
    store.add_document("D", "CT-S1-FUELQTY", [_gas(plant=UNKNOWN_SITE)])
    assert _general(_tree(store), "stationary") == [("D", ["placed_by_category"], "stationary:general")]
    refined = FakeStore()  # the same document, read again: the bill now names the plant
    refined.add_document("D", "CT-S1-FUELQTY", [_gas()])
    tree = _tree(refined)
    assert _lines_with_docs(tree) == {GAS_KC: ["D"]} and _general(tree, "stationary") == []
    chosen = _tree(store, {"D": {"facilityId": "fac-stl2"}})  # or the reviewer picks the facility
    assert _lines_with_docs(chosen) == {GAS_STL: ["D"]} and _general(chosen, "stationary") == []


def test_a_move_saved_from_unassigned_before_this_change_still_applies() -> None:
    store = FakeStore()
    store.add_document("D", "CT-S1-FUELQTY", [_gas(plant=UNKNOWN_SITE)])
    old = {"D": {"placements": [{"from": cl.SUPPORTING_UNASSIGNED, "to": GAS_STL}]}}
    tree = _tree(store, old)
    assert _lines_with_docs(tree) == {GAS_STL: ["D"]} and _general(tree, "stationary") == []
    assert _unassigned(tree) == []
    # a move saved from the General it now shows in works as well, and a move back out of the line returns there
    new = {"D": {"placements": [{"from": "stationary:general", "to": GAS_KC}]}}
    assert _lines_with_docs(_tree(store, new)) == {GAS_KC: ["D"]}


def test_placement_never_changes_a_total() -> None:
    placed_only = FakeStore()
    placed_only.add_document("LINE", "CT-S1-FUELQTY", [_gas(30000)])
    result_without = _service(placed_only).recalculate(_engagement(), _own, None)
    store = FakeStore()
    store.add_document("LINE", "CT-S1-FUELQTY", [_gas(30000)])
    store.add_document("NOFAC", "CT-S1-FUELQTY", [_gas(777, plant=UNKNOWN_SITE)])
    store.add_document("BIO", "CT-S1-FUELQTY", [_gas(555, fuel="Bagasse", plant=UNKNOWN_SITE)])
    result = _service(store).recalculate(_engagement(), _own, None)
    category, base = result["categories"]["stationary_combustion"], result_without["categories"]["stationary_combustion"]
    assert category["total_co2e"] == pytest.approx(base["total_co2e"], rel=1e-12)
    assert category["total_mass_t"] == base["total_mass_t"]
    assert [ln["key"] for ln in result["calculation_lines"]] == [GAS_KC]


def test_a_move_out_of_unassigned_never_pulls_along_records_in_general() -> None:
    slots = cl.document_slots("CT-S1-FUELQTY", [cl.RecordPlacement("stationary"), cl.RecordPlacement(None)])
    assert sorted((s.target, sorted(s.records)) for s in slots) == [
        ("stationary:general", [0]), (cl.SUPPORTING_UNASSIGNED, [1])]
    moved = cl.apply_placements(slots, [{"from": cl.SUPPORTING_UNASSIGNED, "to": GAS_KC}], {GAS_KC})
    assert sorted((s.target, sorted(s.records)) for s in moved) == [(GAS_KC, [1]), ("stationary:general", [0])]
    # a document with nothing unassigned of its own: a move saved before this change still lands (compatibility)
    only = cl.document_slots("CT-S1-FUELQTY", [cl.RecordPlacement("stationary")])
    moved = cl.apply_placements(only, [{"from": cl.SUPPORTING_UNASSIGNED, "to": GAS_KC}], {GAS_KC})
    assert [(s.target, sorted(s.records)) for s in moved] == [(GAS_KC, [0])]


MOBILE_LINE = "s1:mobile:diesel-fuel:vg-trucks"


def _fleet_store() -> FakeStore:
    from backend.tests.services.test_calculation_lines import _mobile

    store = FakeStore()
    store.add_document("M1", "CT-S1-MOBFUEL", [_mobile()])  # one group uses the fuel: on the mobile line by default
    store.add_document("D", "CT-S1-FUELQTY", [_gas(plant=UNKNOWN_SITE)])  # stationary General by default
    return store


def test_a_move_out_of_general_survives_the_category_being_locked_later() -> None:
    from backend.tests.services.test_calculation_lines import _group

    groups = {"vehicle_groups": [_group("Diesel Fuel", "Trucks")]}
    move = {"D": {"placements": [{"from": "stationary:general", "to": MOBILE_LINE}]}}
    everything = list(c for c, _, _ in cl.CATEGORIES)
    unlocked = _tree(_fleet_store(), move, recalculation=groups)
    locked = _tree(_fleet_store(), move, recalculation=groups,
                   enabledCategories=[c for c in everything if c != "stationary"])
    for tree in (unlocked, locked):
        assert sorted(_lines_with_docs(tree)[MOBILE_LINE]) == ["D", "M1"]  # stays where the reviewer put it
        assert _general(tree, "stationary") == []
    # a document nobody moved is not filed into the locked General: unassigned, with the reason
    free = _tree(_fleet_store(), None, recalculation=groups, enabledCategories=[c for c in everything if c != "stationary"])
    assert _unassigned(free) == [("D", ["category_locked"])]
    # and the mobile line's numbers are the same with or without the lock
    def mobile_numbers(**settings: object) -> list[dict]:
        result = _service(_fleet_store()).recalculate(
            _engagement(recalculation=groups, **settings), _own, move)
        return [ln for ln in result["calculation_lines"] if ln["key"] == MOBILE_LINE]
    assert mobile_numbers(enabledCategories=[c for c in everything if c != "stationary"]) == mobile_numbers()
    assert mobile_numbers()


def test_a_general_placed_record_is_reported_beside_the_lines_with_the_reason_it_has_no_line() -> None:
    """The open item and ``calculation_unplaced`` entry of a record the system filed in General keep their reason
    (no facility, no vehicle group...): the reviewer needs it. A record a reviewer moved into General reads
    ``not_on_a_line`` / ``in_general`` (BE-5, unchanged)."""

    store = FakeStore()
    store.add_document("LINE", "CT-S1-FUELQTY", [_gas(30000)])
    store.add_document("NOFAC", "CT-S1-FUELQTY", [_gas(777, plant=UNKNOWN_SITE)])
    result = _service(store).recalculate(_engagement(), _own, None)
    keys = [i["key"] for i in result["needs_input"] if i["kind"] == "not_on_a_line"]
    assert keys == ["not_on_a_line:stationary_combustion:facility_not_in_setup"]
    assert [(d["document_id"], d["reason"]) for d in result["uncounted_values"]["documents"]] == [
        ("NOFAC", "facility_not_in_setup")]
    moved = _service(store).recalculate(_engagement(), _own, {"NOFAC": {"placements": [
        {"from": "stationary:general", "to": "stationary:general"}, {"from": "stationary:general", "to": "mobile:general"}]}})
    assert [i["key"] for i in moved["needs_input"] if i["kind"] == "not_on_a_line"] == [
        "not_on_a_line:mobile_combustion:in_general"]


@pytest.mark.parametrize(("plants", "says"), [
    (["Reno Depot"] * 3, "3 accepted records not counted in this category: Reno Depot is not in Methodology review. Add them in Methodology review."),
    (["Reno Depot"], "1 accepted record not counted in this category: Reno Depot is not in Methodology review. Add it in Methodology review."),
    (["Reno Depot", "RENO  depot", "Troy"], "3 accepted records not counted in this category: Reno Depot and Troy are not in Methodology review. Add them in Methodology review."),
    ([None, None], "2 accepted records not counted in this category: its facility is not in Methodology review. Add them in Methodology review."),
    (["Reno Depot", None], "2 accepted records not counted in this category: its facility is not in Methodology review (Reno Depot). Add them in Methodology review."),
    ([f"Site {n}" for n in "ABCDEFG"], "7 accepted records not counted in this category: Site A, Site B, Site C, Site D, Site E and 2 more are not in Methodology review. Add them in Methodology review."),
])
def test_the_open_item_names_the_facility_that_is_not_in_setup(plants: list[str | None], says: str) -> None:
    store = FakeStore()
    for i, plant in enumerate(plants):
        bill = _gas(777 + i, plant=plant or "x")
        store.add_document(f"D{i}", "CT-S1-FUELQTY", [bill if plant else {k: v for k, v in bill.items() if k not in ("facility_name", "service_address")}])
    result = _service(store).recalculate(_engagement(), _own, None)
    assert [i["message"] for i in result["needs_input"] if i["kind"] == "not_on_a_line"] == [says]
