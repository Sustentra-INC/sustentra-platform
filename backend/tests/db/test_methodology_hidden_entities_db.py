"""PRO-4: entity rows are no longer drawn, so the box Accept never accepts one and nothing lists one as waiting. A
row accepted before that keeps carrying its equity % to a facility with no share entered, exactly as before."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services import methodology_review as rules
from backend.app.services.request_service import Actor
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_facility_list_db import documents_now
from backend.tests.db.test_facility_shares_db import FACILITIES, approach, shares_of
from backend.tests.db.test_methodology_box_actions_db import accept_box, sug
from backend.tests.db.test_methodology_review import act, no_known_values, record, review, suggest  # noqa: F401 - autouse

ROW = "entity:abcd1234ef56"
ENTITY = {"name": "Acme Foods Kent LLC", "facilities": ["Kent Cannery"], "equity_share_pct": 40,
          "financial_control": None, "included": "Yes"}


def put(eid: str, field_id: str, payload: dict[str, Any]) -> None:
    """A record as it was stored before the change: no route can accept an entity row now."""

    asyncio.run(_admin(
        "INSERT INTO workpaper_items (org_id, engagement_id, kind, item_key, payload) "
        "SELECT org_id, id, 'methodology', $2, $3::jsonb FROM engagements WHERE id = $1::uuid",
        eid, field_id, json.dumps(payload)))


def accept_shown(eid: str) -> Any:
    """The list's Accept as the page sends it: a waiting company list must be named."""

    shown = review(eid).json()["facility_list"]
    facilities = [{k: v for k, v in f.items() if k != "source"} for f in shown["facilities"]]
    body = {"signature": shown["signature"], "facilities": facilities} if shown["state"] == "pending" else None
    return call("POST", f"{BASE}/{eid}/methodology-review/facility-shares/accept", "a_member", body)


def kent(eid: str) -> Any:
    return next(r for r in shares_of(eid)["rows"] if r["facility_id"] == "F1")


def test_an_ai_suggested_equity_share_is_not_accepted_with_the_box_and_the_facility_still_asks() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    suggest(eid, "consolidation_approach", sug("Equity Share"))
    suggest(eid, ROW, sug(ENTITY))
    done = accept_box(eid, "boundary")
    assert done.status_code == 200, done.text
    assert kent(eid)["share_pct"] is None  # missing, never 40, 0 or 100
    assert done.json()["accepted"] == ["consolidation_approach"]
    assert ROW not in {s["field_id"] for s in done.json()["skipped"]}
    assert record(eid, ROW)["decision"] is None
    refused = accept_shown(eid)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "facility_share_missing"


def test_a_box_with_only_an_entity_row_waiting_has_nothing_to_accept() -> None:
    eid = create()["id"]
    suggest(eid, ROW, sug(ENTITY))
    refused = accept_box(eid, "boundary")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "nothing_to_accept"
    assert refused.json()["detail"]["skipped"] is not None
    assert ROW not in {s["field_id"] for s in refused.json()["detail"]["skipped"]}


@pytest.mark.parametrize("approach_value", ["Equity Share", "Operational Control"])
def test_an_entity_row_accepted_before_keeps_its_figures_through_a_box_accept(approach_value: str) -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    approach(eid, approach_value)
    old = rules.accept({"field_id": ROW, "suggestion": sug(ENTITY), "decision": None, "history": []},
                       rules.row_field(ROW), Actor(user_id="u1", login="old@example.test", name="Old Accept"),
                       datetime(2026, 12, 1, tzinfo=UTC))
    put(eid, ROW, old)
    before = shares_of(eid)
    assert kent(eid)["share_pct"] == (40.0 if approach_value == "Equity Share" else 100.0)
    suggest(eid, "exclusion:boundary", sug("A joint venture is left out."))
    assert accept_box(eid, "boundary").json()["accepted"] == ["exclusion:boundary"]
    assert shares_of(eid) == before
    assert record(eid, ROW)["decision"]["status"] == "accepted"
    assert review(eid).status_code == 200


def test_an_edited_entity_row_is_not_accepted_with_the_box_either() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    approach(eid, "Equity Share")
    suggest(eid, ROW, sug(ENTITY))
    assert act(eid, ROW, "edit", {"value": {**ENTITY, "equity_share_pct": 70}}).status_code == 200
    suggest(eid, "exclusion:boundary", sug("A joint venture is left out."))
    assert accept_box(eid, "boundary").json()["accepted"] == ["exclusion:boundary"]
    assert record(eid, ROW)["decision"]["status"] == "edited"
    assert kent(eid)["share_pct"] is None


def old_entity(eid: str, value: dict[str, Any] = ENTITY) -> None:
    """An entity row a reviewer accepted before this change."""

    put(eid, ROW, rules.accept({"field_id": ROW, "suggestion": sug(value), "decision": None, "history": []},
                               rules.row_field(ROW), Actor(user_id="u1", login="old@example.test", name="Old Accept"),
                               datetime(2026, 12, 1, tzinfo=UTC)))


def rows(eid: str) -> dict[str, Any]:
    return {r["facility_id"]: r["share_pct"] for r in shares_of(eid)["rows"]}


def recorded(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["facilityShares"]["shares"]


def test_a_carried_share_is_sent_as_the_value_to_show_and_the_accept_records_it() -> None:
    eid = create(settings={"facilities": [{**FACILITIES[0], "added": True}, {**FACILITIES[1], "added": True, "sharePct": 60}]})["id"]
    approach(eid, "Equity Share")
    old_entity(eid)
    assert shares_of(eid)["carried"] == {"F1": 40.0} and rows(eid) == {"F1": 40.0, "F2": 60.0}
    assert accept_shown(eid).status_code == 200
    assert recorded(eid) == {"F1": 40.0, "F2": 60.0}
    assert shares_of(eid)["carried"] == {"F1": 40.0}  # the accept answer and the next read agree


def test_two_facilities_of_one_name_both_get_no_carried_share_and_are_asked() -> None:
    for second, address in (("Kent Cannery", ""), ("Kent Cannery (2 Oak Street)", "2 Oak Street")):
        both = [{**FACILITIES[0], "added": True}, {"facilityId": "F2", "name": second, "address": address, "added": True}]
        eid = create(settings={"facilities": both}, name=second)["id"]
        approach(eid, "Equity Share")
        old_entity(eid)
        assert shares_of(eid)["carried"] == {} and rows(eid) == {"F1": None, "F2": None}
        refused = accept_shown(eid)
        assert refused.json()["detail"]["code"] == "facility_share_missing"
        assert second in refused.json()["detail"]["message"]


@pytest.mark.parametrize("approach_value", ["Operational Control", "Financial Control"])
def test_a_carried_share_neither_counts_nor_shows_under_a_control_approach(approach_value: str) -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    approach(eid, approach_value)
    old_entity(eid)
    assert shares_of(eid)["carried"] == {} and rows(eid) == {"F1": 100.0, "F2": 100.0}


def test_a_waiting_company_list_is_sent_with_the_shares_its_accept_will_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """No facility yet: the company's list waits (PRO-121) and its box must show the 40 %."""

    documents_now(monkeypatch, "Kent Cannery")
    eid = create()["id"]
    approach(eid, "Equity Share")
    old_entity(eid)
    view = review(eid).json()
    assert view["facility_list"]["state"] == "pending"
    facility_id = view["facility_list"]["facilities"][0]["facilityId"]
    assert view["facility_shares"]["carried"] == {facility_id: 40.0}
    done = accept_shown(eid)
    assert done.status_code == 200, done.text
    assert done.json()["carried"] == {facility_id: 40.0} and recorded(eid) == {facility_id: 40.0}


def test_a_bracket_that_is_not_the_address_makes_another_facility_not_a_shared_name() -> None:
    both = [{**FACILITIES[0], "added": True},
            {"facilityId": "F2", "name": "Kent Cannery (Annex)", "address": "2 Oak Street", "added": True}]
    eid = create(settings={"facilities": both})["id"]
    approach(eid, "Equity Share")
    old_entity(eid)
    assert shares_of(eid)["carried"] == {"F1": 40.0} and rows(eid) == {"F1": 40.0, "F2": None}


def test_a_note_left_on_an_entity_row_is_listed_with_the_notes_no_longer_shown() -> None:
    eid = create()["id"]
    suggest(eid, ROW, sug(ENTITY))
    assert review(eid).json()["unplaced_notes"] == []
    posted = call("POST", f"{BASE}/{eid}/comments", "a_member",
                  {"target_type": "methodology_field", "target_key": ROW, "body": "Ownership paper is missing."})
    assert posted.status_code == 201, posted.text
    [listed] = review(eid).json()["unplaced_notes"]
    assert listed["notes_key"] == ROW and listed["notes_count"] == 1 and listed["latest_note_at"]
    assert listed["target_type"] == "methodology_field" and listed["label"] == "Organizational boundary › Entity"
