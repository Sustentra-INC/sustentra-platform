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
