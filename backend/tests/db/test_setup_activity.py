"""B-7: the Setup autosave logs only real changes, and a run of saves by one person shows once in the feed.

Needs TEST_DATABASE_URL and TEST_APP_DATABASE_URL (the seed and helpers of test_engagements.py).
"""

from __future__ import annotations

import asyncio
import csv
import io
from datetime import timedelta
from typing import Any

from backend.tests.db.test_engagement_activity import T0, ev, feed, items, names  # noqa: F401
from backend.tests.db.test_engagements import (  # noqa: F401
    A_ADMIN, A_MEMBER, BASE, SETUP, _admin, call, create, pytestmark, seeded,
)


def _updates(engagement_id: str) -> list[dict[str, Any]]:
    import json
    rows = asyncio.run(_admin(
        "SELECT metadata FROM audit_logs WHERE event_type = 'engagement_updated' AND target_id = $1 "
        "ORDER BY created_at, id", engagement_id))
    return [json.loads(r["metadata"]) if isinstance(r["metadata"], str) else dict(r["metadata"]) for r in rows]


def _patch(engagement_id: str, body: dict[str, Any]) -> Any:
    response = call("PATCH", f"{BASE}/{engagement_id}", "a_member", body)
    assert response.status_code == 200, response.text
    return response


def test_a_save_that_changes_nothing_writes_no_event() -> None:
    eng = create()
    stored = call("GET", f"{BASE}/{eng['id']}").json()
    _patch(eng["id"], {"name": stored["name"], "client_name": stored["client_name"],
                       "reporting_period_start": stored["reporting_period_start"],
                       "reporting_period_end": stored["reporting_period_end"], "settings": stored["settings"]})
    _patch(eng["id"], {"name": stored["name"]})
    assert _updates(eng["id"]) == []


def test_a_save_that_changes_one_field_names_only_that_field() -> None:
    eng = create()
    stored = call("GET", f"{BASE}/{eng['id']}").json()
    _patch(eng["id"], {"name": "Renamed", "client_name": stored["client_name"], "settings": stored["settings"]})
    assert _updates(eng["id"]) == [{"fields": ["name"]}]
    got = [i for i in items(eng["id"]) if i["event_type"] == "engagement_updated"]
    assert [i["summary"] for i in got] == ["Claire Q. changed Setup: name"]
    assert "count" not in got[0]


def test_a_settings_change_lists_only_the_changed_settings_keys() -> None:
    eng = create()
    stored = call("GET", f"{BASE}/{eng['id']}").json()
    _patch(eng["id"], {"name": stored["name"], "settings": {**stored["settings"], "assuranceLevel": "Reasonable"}})
    assert _updates(eng["id"]) == [{"fields": ["settings"], "changedKeys": ["assuranceLevel"]}]
    got = [i for i in items(eng["id"]) if i["event_type"] == "engagement_updated"]
    assert got[0]["summary"] == "Claire Q. changed Setup: assurance level"


def test_a_name_and_a_setting_changed_together_name_both() -> None:
    eng = create()
    stored = call("GET", f"{BASE}/{eng['id']}").json()
    _patch(eng["id"], {"name": "Renamed again", "settings": {**stored["settings"], "assuranceLevel": "Reasonable"}})
    got = [i for i in items(eng["id"]) if i["event_type"] == "engagement_updated"]
    assert got[0]["summary"] == "Claire Q. changed Setup: assurance level, name"


def test_archiving_is_still_logged() -> None:
    eng = create()
    _patch(eng["id"], {"status": "archived"})
    assert [i["event_type"] for i in items(eng["id"])][0] == "engagement_archived"


def _save(eng: str, minutes: float, fields: list[str], actor: Any = A_MEMBER, role: str = "org_member") -> None:
    ev(eng, "engagement_updated", {"fields": fields, **({"changedKeys": ["facilities"]} if fields == ["settings"] else {})},
       actor=actor, role=role, at=T0 + timedelta(minutes=minutes))


def test_five_saves_within_two_minutes_show_one_row_and_the_csv_keeps_five() -> None:
    eng = create()["id"]
    for n in range(5):
        _save(eng, n * 0.5, ["name"] if n % 2 else ["settings"])
    got = [i for i in items(eng) if i["event_type"] == "engagement_updated"]
    assert len(got) == 1
    assert got[0]["count"] == 5 and len(got[0]["event_ids"]) == 5
    assert got[0]["first_at"].startswith("2030-08-20T12:00:00") and got[0]["at"].startswith("2030-08-20T12:02:00")
    assert got[0]["summary"] == "Claire Q. changed Setup (5 saves): name, and the facilities in Methodology review"
    csv_text = call("GET", f"{BASE}/{eng}/activity/export.csv", "a_member").text
    rows = [r for r in csv.DictReader(io.StringIO(csv_text)) if r["event"] == "engagement_updated"]
    assert len(rows) == 5


def test_saves_that_change_only_the_facilities_name_methodology_review() -> None:
    eng = create()["id"]
    ev(eng, "engagement_updated", {"fields": ["settings"], "changedKeys": ["facilities", "facilityDraft"]}, at=T0)
    got = [i for i in items(eng) if i["event_type"] == "engagement_updated"]
    assert got[0]["summary"] == "Claire Q. changed the facilities in Methodology review"
    _save(eng, 1, ["settings"])
    _save(eng, 2, ["settings"])
    got = [i for i in items(eng) if i["event_type"] == "engagement_updated"]
    assert [i["summary"] for i in got] == ["Claire Q. changed the facilities in Methodology review (3 saves)"]


def test_another_persons_event_or_a_long_pause_starts_a_new_row() -> None:
    eng = create()["id"]
    _save(eng, 0, ["name"])
    _save(eng, 1, ["name"])
    _save(eng, 2, ["name"], actor=A_ADMIN, role="org_admin")  # another person between
    _save(eng, 3, ["name"])
    _save(eng, 4, ["name"])
    _save(eng, 4 + 5.01, ["name"])  # newest, more than 5 minutes after the one before it
    got = [i for i in items(eng) if i["event_type"] == "engagement_updated"]
    assert [i.get("count") for i in got] == [None, 2, None, 2]  # newest first
    # An event of another kind between two saves splits them too.
    eng2 = create()["id"]
    _save(eng2, 0, ["name"])
    ev(eng2, "document_uploaded", {"document_id": "d1"}, at=T0 + timedelta(minutes=1))
    _save(eng2, 2, ["name"])
    assert [i.get("count") for i in items(eng2) if i["event_type"] == "engagement_updated"] == [None, None]


def test_a_run_of_saves_is_not_split_across_pages() -> None:
    eng = create()["id"]
    ev(eng, "document_uploaded", {"document_id": "d1"}, at=T0 - timedelta(minutes=30))
    for n in range(7):
        _save(eng, n, ["name"])
    first = feed(eng, "?limit=2").json()
    assert len(first["items"]) == 1 and first["items"][0]["count"] == 7  # all seven read past the page size
    assert first["items"][0]["summary"] == "Claire Q. changed Setup (7 saves): name"
    second = feed(eng, f"?limit=2&cursor={first['next_cursor']}").json()
    assert second["items"][0]["event_type"] == "document_uploaded"
    assert all(i["event_type"] != "engagement_updated" for i in second["items"])
    one = feed(eng, "?limit=1").json()  # a page that ends inside the run still shows the whole run once
    assert one["items"][0]["count"] == 7
