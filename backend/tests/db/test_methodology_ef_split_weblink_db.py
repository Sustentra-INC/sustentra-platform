"""Methodology: the Emission factors source box is two boxes (Scope 1, Scope 2), and Process-specific calculations
carries a weblink (Claire's sheet, rows 19 and 22), through the real app and Postgres. No AI call is made.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json

from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    _admin,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_methodology_box_actions_db import mark
from backend.tests.db.test_methodology_boxes_db import decided, note, seed
from backend.tests.db.test_methodology_review import act, add_row, record, review
from backend.tests.db.test_methodology_review import no_known_values  # noqa: F401 - autouse fixture

HUB = {"database": "EPA GHG Emission Factors Hub", "edition": "2025", "source_id": None}


def accept_box(eid: str, box: str):
    return call("POST", f"{BASE}/{eid}/methodology-review/boxes/{box}/accept", "a_member")


def history(eid: str, box: str) -> dict:
    return call("GET", f"{BASE}/{eid}/methodology-review/boxes/{box}/history", "a_member").json()


def test_notes_on_the_old_emission_factors_box_are_listed_as_no_longer_shown_and_never_moved() -> None:
    eid = create()["id"]
    assert note(eid, "factors", "Which Hub year?").status_code == 201  # written before the box was split
    assert note(eid, "factors_scope1", "A note on the new box").status_code == 201
    body = review(eid).json()
    assert [(n["notes_key"], n["notes_count"]) for n in body["unplaced_notes"]] == [("factors", 1)]
    assert {b["notes_key"] for b in body["boxes"]} >= {"factors_scope1", "factors_scope2"}


def test_each_scope_box_has_its_own_accept_and_history_and_old_accepts_are_read_into_them() -> None:
    eid = create()["id"]
    s1 = add_row(eid, "factor:scope1").json()["field_id"]
    s2 = add_row(eid, "factor:scope2").json()["field_id"]
    for field_id in (s1, s2):
        assert act(eid, field_id, "edit", {"value": HUB}).status_code == 200
    first = accept_box(eid, "factors_scope1")
    assert first.status_code == 200 and first.json()["accepted"] == [s1]
    assert record(eid, s2)["decision"]["status"] == "edited"  # the other scope's box was not touched
    assert accept_box(eid, "factors").status_code == 404  # the old box is not on the page any more
    # an Accept the audit log holds from before the split reads into the box that holds the rows it took
    asyncio.run(_admin(
        "INSERT INTO audit_logs (org_id, event_type, target_type, target_id, metadata) "
        "SELECT org_id, 'methodology_box_accepted', 'engagement', id::text, $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps({"box": "factors", "count": 2, "field_ids": ["factor:scope1:old000000001", "factor:scope2:old000000002"],
                         "at": "2026-11-20T10:00:00.000Z"})))
    one = [e for e in history(eid, "factors_scope1")["items"] if e["scope"] == "box" and e["field_ids"][0].endswith("old000000001")]
    two = [e for e in history(eid, "factors_scope2")["items"] if e["scope"] == "box" and e["field_ids"][0].endswith("old000000002")]
    assert len(one) == 1 and one[0]["count"] == 1 and one[0]["field_ids"] == ["factor:scope1:old000000001"]
    assert len(two) == 1 and two[0]["count"] == 1 and two[0]["field_ids"] == ["factor:scope2:old000000002"]


def test_process_specific_calculations_keeps_text_and_a_weblink_through_edit_accept_and_revert() -> None:
    eid = create()["id"]
    field = "calculation:process"
    seed(eid, field, decided("Boiler model"))  # an older value: plain text
    assert record(eid, field)["decision"]["value"] == {"text": "Boiler model", "url": ""}  # read as text with no link
    assert next(c for c in review(eid).json()["catalog"] if c["field_id"] == field)["link"] is True
    saved = act(eid, field, "edit", {"value": {"text": "Boiler model v3", "url": "https://example.org/models/boiler"}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["decision"]["value"] == {"text": "Boiler model v3", "url": "https://example.org/models/boiler"}
    assert act(eid, field, "accept").status_code == 200
    assert record(eid, field)["decision"]["value"]["url"] == "https://example.org/models/boiler"
    cleared = act(eid, field, "edit", {"value": {"text": "Boiler model v3", "url": ""}})
    assert cleared.status_code == 200 and cleared.json()["decision"]["value"]["url"] == ""
    reverted = act(eid, field, "revert")
    assert reverted.status_code == 200 and reverted.json()["decision"]["value"]["url"] == "https://example.org/models/boiler"


def test_a_weblink_that_is_not_http_or_https_is_refused_by_the_server() -> None:
    eid = create()["id"]
    for bad in ("javascript:alert(1)", "data:text/html,x", "example.org", "https://" + "a" * 2100):
        refused = act(eid, "calculation:process", "edit", {"value": {"text": "Model", "url": bad}})
        assert refused.status_code == 422, bad
    assert record(eid, "calculation:process")["decision"] is None


def _legacy_accept(eid: str, ids: list[str]) -> None:
    asyncio.run(_admin(
        "INSERT INTO audit_logs (org_id, event_type, target_type, target_id, metadata) "
        "SELECT org_id, 'methodology_box_accepted', 'engagement', id::text, $2::jsonb FROM engagements WHERE id = $1::uuid",
        eid, json.dumps({"box": "factors", "count": len(ids), "field_ids": ids, "at": "2026-11-20T10:00:00.000Z"})))


def test_a_box_history_still_has_its_limit_of_entries_when_the_other_scopes_old_accepts_are_newer() -> None:
    eid = create()["id"]
    _legacy_accept(eid, ["factor:scope1:old000000001"])
    _legacy_accept(eid, ["factor:scope2:old000000002"])
    _legacy_accept(eid, ["factor:scope2:old000000003"])
    one = call("GET", f"{BASE}/{eid}/methodology-review/boxes/factors_scope1/history?limit=1", "a_member").json()["items"]
    assert [e["field_ids"] for e in one if e["scope"] == "box"] == [["factor:scope1:old000000001"]]


def test_a_request_filed_on_the_old_factors_box_can_be_reopened_but_not_made_again() -> None:
    eid = create()["id"]
    assert mark(eid, "box:boundary").status_code == 201
    assert call("POST", f"{BASE}/{eid}/requests/send", "a_member", {"askIds": ["ASK-METH-box:boundary"]}).status_code == 200
    assert call("POST", f"{BASE}/{eid}/requests/ASK-METH-box:boundary/resolve", "a_member", {}).status_code == 200
    asyncio.run(_admin(
        "UPDATE workpaper_items SET payload = jsonb_set(payload, '{source,fieldKey}', '\"box:factors\"') "
        "WHERE engagement_id = $1::uuid AND item_key = 'ASK-METH-box:boundary'", eid))
    assert call("POST", f"{BASE}/{eid}/requests/ASK-METH-box:boundary/reopen", "a_member").status_code == 200
    assert mark(eid, "box:factors").status_code == 404
