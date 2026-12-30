"""PRO-159: "Undo accept" on a whole Methodology box, through the real app and Postgres RLS. No AI call."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_facility_shares_db import FACILITIES, save_shares, shares_of
from backend.tests.db.test_methodology_box_actions_db import accept_box, history, sug
from backend.tests.db.test_methodology_review import act, no_known_values, record, review, suggest  # noqa: F401 - no_known_values is an autouse fixture

STATIONARY, MOBILE = "category:scope1:stationary", "category:scope1:mobile"
APPROACH = "consolidation_approach"


def box_of(eid: str, box: str) -> dict[str, Any]:
    return next(b for b in review(eid).json()["boxes"] if b["box"] == box)


def undo(eid: str, box: str, version: str | None = None, token: str = "a_member") -> Any:
    version = box_of(eid, box)["version"] if version is None else version
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/{box}/undo-accept", token, {"version": version})


def status(eid: str, field_id: str) -> tuple[str, Any]:
    decision = record(eid, field_id)["decision"] or {"status": "pending", "value": None}
    return decision["status"], decision["value"]


def undone_events() -> list[dict[str, Any]]:
    rows = asyncio.run(_admin("SELECT metadata::text AS m FROM audit_logs "
                              "WHERE event_type = 'methodology_box_accept_undone' ORDER BY created_at, id"))
    return [json.loads(r["m"]) for r in rows]


def test_every_field_goes_back_to_what_it_was_values_kept() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    before = record(eid, MOBILE)["decision"]
    assert accept_box(eid, "scope1").status_code == 200
    done = undo(eid, "scope1")
    assert done.status_code == 200, done.text
    assert sorted(done.json()["undone"]) == [MOBILE, STATIONARY]
    assert status(eid, STATIONARY) == ("pending", None)  # the suggestion is there again, waiting
    assert record(eid, STATIONARY)["suggestion"]["value"] == "Yes"
    assert record(eid, MOBILE)["decision"] == before  # edited, by the same person at the same time
    # accepted again, it is as the first time
    assert accept_box(eid, "scope1").status_code == 200
    assert status(eid, STATIONARY) == ("accepted", "Yes") and status(eid, MOBILE) == ("accepted", "Yes")


def test_history_logs_it_once_with_who_and_when() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    assert undo(eid, "scope1").status_code == 200
    items = history(eid, "scope1").json()["items"]
    [entry] = [i for i in items if i["action"] == "undo_accept_box"]
    assert entry["text"] == "Undo accept on 2 items in 'Scope 1 emission categories'"
    assert entry["by"]["login"] == "member@acme.test" and entry["at"] == items[0]["at"]
    assert len(items) == 4  # the accept (one box entry, two field entries) and the one undo
    [event] = undone_events()
    assert set(event) == {"box", "count", "field_ids", "at"} and event["count"] == 2


def test_only_the_latest_accept_is_taken_back() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    accept_box(eid, "scope1")
    assert undo(eid, "scope1").json()["undone"] == [MOBILE]
    assert status(eid, STATIONARY) == ("accepted", "Yes") and status(eid, MOBILE) == ("edited", "Yes")


def test_refused_when_the_box_changed_meanwhile_and_when_nothing_is_accepted() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    suggest(eid, MOBILE, sug("No"))
    accept_box(eid, "scope1")
    seen = box_of(eid, "scope1")["version"]
    assert act(eid, MOBILE, "edit", {"value": "Yes"}).status_code == 200
    refused = undo(eid, "scope1", seen)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "busy_try_again"
    assert status(eid, STATIONARY) == ("accepted", "Yes") and not undone_events()
    assert undo(eid, "scope1").status_code == 200  # read again, it works
    again = undo(eid, "scope1")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "not_accepted"


def test_another_organisation_cannot_undo() -> None:
    eid = create()["id"]
    suggest(eid, STATIONARY, sug("Yes"))
    accept_box(eid, "scope1")
    assert undo(eid, "scope1", token="b_member").status_code == 404
    assert status(eid, STATIONARY) == ("accepted", "Yes")


# --- the Organizational boundary box: its Accept covers the facility list ---------------------------------------------

def accept_boundary(eid: str) -> Any:
    facilities = call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]["facilities"]
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/boundary/accept", "a_member",
                {"facilities": facilities})


def settings_of(eid: str) -> dict[str, Any]:
    return call("GET", f"{BASE}/{eid}", "a_member").json()["settings"]


def boundary() -> str:
    eid = create(settings={"facilities": FACILITIES})["id"]
    suggest(eid, APPROACH, sug("Operational Control"))
    return eid


def test_the_boundary_accept_takes_the_facility_list_with_it_and_undo_takes_both_back() -> None:
    eid = boundary()
    done = accept_boundary(eid)
    assert done.status_code == 200, done.text
    assert done.json()["facility_shares"]["state"] == "accepted" and done.json()["list_refused"] is None
    assert shares_of(eid)["state"] == "accepted"
    assert undo(eid, "boundary").status_code == 200
    assert status(eid, APPROACH) == ("pending", None)
    assert "facilityShares" not in settings_of(eid)
    assert [f["name"] for f in settings_of(eid)["facilities"]] == ["Kent Cannery", "Kent Plant"]  # values kept
    [entry] = [i for i in history(eid, "boundary").json()["items"] if i["action"] == "undo_accept_box"]
    assert entry["text"].startswith("Undo accept on 2 items")


def test_the_list_alone_is_accepted_again_after_an_edit_and_undone_to_the_accept_before() -> None:
    eid = boundary()
    accept_boundary(eid)
    first = settings_of(eid)["facilityShares"]
    assert save_shares(eid, None, None, None).status_code == 200  # no change: still accepted
    assert shares_of(eid)["state"] == "accepted"
    current = call("GET", f"{BASE}/{eid}", "a_member").json()
    changed = {**current["settings"], "facilities": [*current["settings"]["facilities"], {"facilityId": "F3", "name": "Kent Depot"}]}
    assert call("PATCH", f"{BASE}/{eid}", "a_member", {"settings": changed, "facilities_rev": current["facilities_rev"]}).status_code == 200
    assert shares_of(eid)["state"] == "pending"  # adding a row clears the list's accept
    done = accept_boundary(eid)  # nothing left to accept among the fields: the list alone
    assert done.status_code == 200, done.text
    assert done.json()["accepted"] == [] and shares_of(eid)["state"] == "accepted"
    assert undo(eid, "boundary").status_code == 200
    assert status(eid, APPROACH) == ("accepted", "Operational Control")  # accepted before that click
    assert shares_of(eid)["state"] == "pending"
    assert settings_of(eid)["facilityShares"]["shares"] == first["shares"]


def test_a_refused_list_keeps_the_fields_accepted_and_says_why() -> None:
    eid = create(settings={"facilities": FACILITIES})["id"]
    suggest(eid, APPROACH, sug("Equity Share"))
    done = accept_boundary(eid)
    assert done.status_code == 200, done.text
    assert done.json()["accepted"] == [APPROACH]
    assert "Enter a share for every facility" in done.json()["list_refused"]
    assert shares_of(eid)["state"] == "pending"
    again = accept_boundary(eid)
    assert again.status_code == 409 and "Enter a share for every facility" in again.json()["detail"]["message"]
