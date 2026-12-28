"""PRO-97: a record is on its Level 2's Company-wide line unless the plan splits it; then on the line that names it."""

from __future__ import annotations

from typing import Any

from backend.app.services import calculation_lines as cl
from backend.tests.services.test_calculation_lines import KC, STL, _gas, _general_docs
from backend.tests.services.test_engagement_recalculation_service import FakeStore
from backend.tests.services.test_line_plan import COMPANY_KEY, _engagement, _entry, _gas_store, _named, _plan, _tree


def _documents(tree: dict[str, Any]) -> dict[str, list[str]]:
    return {line["line"]["key"]: sorted(d["document_id"] for d in line["documents"])
            for scope in tree["blocks"]["supporting"]["scopes"] for category in scope["categories"]
            for level2 in category["level2s"] for line in level2["lines"]}


def _unassigned(tree: dict[str, Any]) -> list[str]:
    """The documents on no line: in their category's General folder."""

    return sorted(_general_docs(tree, "stationary"))


def test_with_no_plan_every_record_is_on_the_company_wide_line() -> None:
    store = _gas_store("Kansas City Plant", "St Louis Plant", "Somewhere Else Ltd")
    tree = _tree(store, _engagement())
    assert _documents(tree) == {COMPANY_KEY: ["G0", "G1", "G2"]} and _unassigned(tree) == []


def test_a_named_line_takes_the_records_that_name_one_of_its_members_and_no_line_takes_the_others() -> None:
    north = _named("entity", "North")
    north["members"] = [{"kind": "facility", "value": "Kansas City Plant"}]
    south = _named("entity", "South")
    south["members"] = [{"kind": "account", "value": "55-100"}]
    store = _gas_store("Kansas City Plant", "Somewhere Else Ltd")
    store.add_document("A", "CT-S1-FUELQTY", [{**_gas(plant="Nowhere"), "account_number": ("55100", None)}])
    tree = _tree(store, _engagement(_plan(stationary__natural_gas=[north, south])))
    keys = {line["label"]: line["key"] for line in tree["lines"]}
    documents = _documents(tree)
    assert documents[keys["North"]] == ["G0"] and documents[keys["South"]] == ["A"]
    assert _unassigned(tree) == ["G1"]  # never a guess


def test_a_record_that_two_lines_name_is_on_neither() -> None:
    lines = [_named("entity", name) for name in ("North", "South")]
    for line in lines:
        line["members"] = [{"kind": "facility", "value": "Kansas City Plant"}]
    tree = _tree(_gas_store(), _engagement(_plan(stationary__natural_gas=lines)))
    assert _unassigned(tree) == ["G0"]


def test_a_facility_plan_takes_its_facilitys_records_and_leaves_the_others_unassigned() -> None:
    plan = _plan(stationary__natural_gas=[_entry("facility", f["facilityId"], f["name"]) for f in (KC, STL)])
    tree = _tree(_gas_store("Kansas City Plant", "Somewhere Else Ltd"), _engagement(plan))
    assert _documents(tree)["s1:stationary:natural-gas:fac-kc01"] == ["G0"] and _unassigned(tree) == ["G1"]


def test_a_move_saved_from_unassigned_still_applies_to_the_company_line_when_the_migration_marked_it() -> None:
    store = FakeStore()
    store.add_document("G0", "CT-S1-FUELQTY", [_gas(plant="Kansas City Plant")])
    own = cl.normalize_evidence_lines([{"category": "stationary", "level2_label": "Natural gas",
                                        "anchor_kind": "facility", "anchor_id": "fac-kc01", "label": "Boilers"}])
    to = own[0]["key"]
    for marked, expected in ((False, COMPANY_KEY), (True, to)):
        move = {"from": "supporting:unassigned", "to": to, **({"fromNoLine": True} if marked else {})}
        tree = _tree(store, _engagement(evidenceLines=own), {"G0": {"placements": [move]}})
        assert _documents(tree).get(expected) == ["G0"], (marked, _documents(tree))
