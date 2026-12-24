# ruff: noqa: F811
"""BE-5: the General folder under each emission category of the Evidence tree.

Through the real app and Postgres, like ``test_evidence_actions``. General is a fixed place (``<category>:general``):
always in the tree, last in its category, a valid target for a document move, and not a calculation line, so what is
filed there feeds no line and never changes a total.
"""

from __future__ import annotations

from typing import Any

from backend.app.services import calculation_lines as cl
from backend.tests.db.test_engagements import A_MEMBER, call
from backend.tests.db.test_evidence_actions import (  # noqa: F401 - `seeded` is an autouse fixture
    GAS_KENT,
    PROPANE,
    create_line,
    events,
    make_engagement,
    move,
    path,
    recalculate,
    seeded,
    store,
    tree_lines,
)
from backend.tests.services.test_engagement_recalculation_service import FakeStore

GENERAL_KEYS = sorted(f"{key}:general" for key, _, _ in cl.CATEGORIES)


def categories(engagement_id: str, token: str = "a_member") -> dict[str, dict[str, Any]]:
    tree = call("GET", path(engagement_id, "evidence-tree"), token).json()
    return {c["category"]: c for s in tree["blocks"]["supporting"]["scopes"] for c in s["categories"]}


def totals(result: dict[str, Any]) -> dict[str, Any]:
    """Everything a recalculation says about the numbers, except where lines are drawn."""

    return {k: v for k, v in result.items()
            if k not in ("calculation_lines", "calculation_unplaced", "uncounted_values")}


def test_general_is_under_every_category_even_in_an_empty_engagement(store: FakeStore) -> None:
    engagement_id = make_engagement(store, facilities=[])
    found = categories(engagement_id)
    assert set(found) == {key for key, _, _ in cl.CATEGORIES}
    for key, category in found.items():
        assert category["level2s"] == []
        general = category["general"]
        assert {k: general[k] for k in ("key", "label", "kind", "feedsCalculation", "documents")} == {
            "key": f"{key}:general", "label": "Unassigned", "kind": "general", "feedsCalculation": False,
            "documents": []}
        assert general["counts"]["documents"] == 0


def test_a_document_can_be_placed_in_general_and_back_and_the_move_is_audited(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=2)
    general = "stationary:general"
    moved = move(engagement_id, "D0", GAS_KENT, general)
    assert moved.status_code == 200, moved.text
    assert moved.json()["payload"]["placements"] == [{"from": GAS_KENT, "to": general}]
    assert tree_lines(engagement_id)[GAS_KENT] == ["D1"]
    node = categories(engagement_id)["stationary"]["general"]
    assert [d["document_id"] for d in node["documents"]] == ["D0"]
    assert node["documents"][0]["placement_from"] == general
    assert node["counts"]["documents"] == 1 and node["counts"]["values"] > 0  # reviewable like any other
    assert categories(engagement_id)["stationary"]["counts"]["documents"] == 2  # General counts in its category
    [event] = [e for e in events(engagement_id) if e["event_type"] == "evidence_document_moved"]
    assert event["actor_user_id"] == A_MEMBER
    assert event["metadata"]["to"] == general and event["metadata"]["to_label"] == "Stationary combustion · Unassigned"
    back = move(engagement_id, "D0", general, GAS_KENT)
    assert back.status_code == 200 and tree_lines(engagement_id)[GAS_KENT] == ["D0", "D1"]
    assert categories(engagement_id)["stationary"]["general"]["documents"] == []


def test_a_move_onto_a_company_wide_line_is_audited_by_the_instrument_type(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    created = create_line(engagement_id, category="contractual", level2_label="PPAs", anchor_kind="company",
                          anchor_id=None, label="Company-wide")
    assert created.status_code == 201, created.text
    target = created.json()["line"]["key"]
    assert target == "s2:contractual:ppas:company"
    assert move(engagement_id, "D0", GAS_KENT, target).status_code == 200
    [event] = [e for e in events(engagement_id) if e["event_type"] == "evidence_document_moved"]
    assert event["metadata"]["to_label"] == "PPAs"


def test_every_category_has_a_general_a_document_can_go_to_and_lookalikes_are_refused(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    here = GAS_KENT
    for key in GENERAL_KEYS:
        done = move(engagement_id, "D0", here, key)
        assert done.status_code == 200, (key, done.text)
        here = key
        assert [d["document_id"] for d in categories(engagement_id)[key.split(":")[0]]["general"]["documents"]] == ["D0"]
    for bad in ("stationary:generl", "nothing:general", "general", "stationary:general:x"):
        refused = move(engagement_id, "D0", here, bad)
        assert refused.status_code == 422, (bad, refused.text)


def test_general_feeds_no_line_so_its_values_are_left_out_loudly_and_come_back_when_moved(store: FakeStore) -> None:
    """A value counts only when its document is on a calculation line (Evidence rule, same as Unassigned): a document in
    General is counted nowhere until moved, and the recalculation says so (an open item and the left-out list)."""

    engagement_id = make_engagement(store, docs=2)
    before = recalculate(store, engagement_id)
    assert not [i for i in before["needs_input"] if i["kind"] == "not_on_a_line"]
    assert move(engagement_id, "D0", GAS_KENT, "stationary:general").status_code == 200
    after = recalculate(store, engagement_id)
    assert [ln["key"] for ln in after["calculation_lines"]] == [GAS_KENT]
    assert after["comparisons"] != before["comparisons"]  # the total moved: the document no longer counts ...
    [item] = [i for i in after["needs_input"] if i["kind"] == "not_on_a_line"]  # ... and it is never silent
    assert item["category"] == "stationary_combustion"
    assert "Unassigned" in item["message"] and "SECRET-CLIENT-TEXT-D0.pdf" in item["message"]
    assert "D1.pdf" not in item["message"] and "Move it from Unassigned onto a calculation line" in item["message"]
    assert {d["document_id"]: d["reason"] for d in after["uncounted_values"]["documents"]} == {"D0": "not_on_a_line"}
    assert move(engagement_id, "D0", "stationary:general", GAS_KENT).status_code == 200
    again = recalculate(store, engagement_id)
    assert totals(again) == totals(before) and again["calculation_lines"] == before["calculation_lines"]


def test_general_is_not_reachable_from_another_org(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    assert call("GET", path(engagement_id, "evidence-tree"), "b_member").status_code == 404
    assert call("POST", path(engagement_id, "documents/D0/placements"), "b_member",
                {"from": GAS_KENT, "to": "stationary:general"}).status_code == 404
    assert tree_lines(engagement_id)[GAS_KENT] == ["D0"]


def test_the_open_item_takes_its_category_from_the_folder_not_the_document_type(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=2)
    assert move(engagement_id, "D0", GAS_KENT, "mobile:general").status_code == 200
    assert move(engagement_id, "D1", GAS_KENT, "purchased_energy:general").status_code == 200
    result = recalculate(store, engagement_id)
    items = {i["category"]: i for i in result["needs_input"] if i["kind"] == "not_on_a_line"}
    assert set(items) == {"mobile_combustion", "purchased_electricity"}
    assert "SECRET-CLIENT-TEXT-D0.pdf" in items["mobile_combustion"]["message"]
    assert "SECRET-CLIENT-TEXT-D1.pdf" in items["purchased_electricity"]["message"]
    assert {d["document_id"]: d["reason"] for d in result["uncounted_values"]["documents"]} == {
        "D0": "not_on_a_line", "D1": "not_on_a_line"}  # the reason code the frontend knows


def test_the_name_general_is_reserved_for_the_folders(store: FakeStore) -> None:
    engagement_id = make_engagement(store, docs=1)
    for label in ("General", "general", "  GENERAL ", "Unassigned", " unassigned"):
        refused = create_line(engagement_id, level2_label=label, label="Something at Kent")
        assert refused.status_code == 409, (label, refused.text)
        assert refused.json()["detail"]["code"] == "name_reserved"
    assert create_line(engagement_id, level2_label="General fuel", label="x at Kent").status_code == 201
    assert create_line(engagement_id, level2="general", level2_label="Propane", label="p").status_code == 409
    assert create_line(engagement_id, **{k: v for k, v in PROPANE.items()}).status_code == 201
    for name in ("General", "general ", "Unassigned", "UNASSIGNED "):
        renamed = call("PATCH", path(engagement_id, "evidence-fuels/stationary/propane"), body={"name": name})
        assert renamed.status_code == 409 and renamed.json()["detail"]["code"] == "name_reserved", name
    ok = call("PATCH", path(engagement_id, "evidence-fuels/stationary/natural-gas"), body={"name": "General gas"})
    assert ok.status_code == 200
    # nor may a line (Level 3) take either name, new or renamed
    for label in ("Unassigned", "general"):
        refused = create_line(engagement_id, level2_label="Butane", label=label)
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "name_reserved", refused.text
    mine = create_line(engagement_id, level2_label="Butane", label="Yard")
    assert mine.status_code == 201
    key = mine.json()["line"]["key"]
    renamed = call("PATCH", path(engagement_id, f"evidence-lines/{key}"), body={"label": "UNASSIGNED"})
    assert renamed.status_code == 409 and renamed.json()["detail"]["code"] == "name_reserved", renamed.text
