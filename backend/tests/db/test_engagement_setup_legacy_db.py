"""BE-1 regression: old data must survive the frontend echoing GET back on every autosave.

Needs the test databases (see test_engagements.py, whose seed and helpers it reuses).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.tests.db.test_engagements import (  # noqa: F401
    BASE, _admin, call, create, pytestmark, seeded,
)


def _patch(engagement_id: str, settings: dict, token: str = "a_member") -> Any:
    return call("PATCH", f"{BASE}/{engagement_id}", token, {"settings": settings})


def _contact(n: int = 1) -> dict:
    return {"name": f"Contact {n}", "email": f"c{n}@client.test"}


LEGACY = {
    "clientContact": {"name": "Cat", "email": "", "company": ""},  # partially filled
    "engagementTeam": [
        {"name": "Dana Reyes", "login": "dana@verifier.test"},
        {"name": "Login Three", "login": "login3"},
        {"name": "M. Osei", "login": "mosei"},
        {"name": "Twin", "login": "same"},
        {"name": "Twin Two", "login": "same"},  # a duplicate login
        {"name": "", "login": "noname"},  # no name
    ],
    "materialityThreshold": "5% of total",
}


def _seed_raw(settings: dict) -> str:
    eng_id = create()["id"]
    asyncio.run(_admin("UPDATE engagements SET settings = $2::jsonb WHERE id = $1::uuid", eng_id,
                       json.dumps(settings)))
    return eng_id


@pytest.mark.parametrize("settings", [
    LEGACY,
    {"materialityThreshold": "0%"}, {"materialityThreshold": "150%"}, {"materialityThreshold": "5"},
    {"clientContact": {"name": "", "email": ""}},  # the frontend default
    {"clientContact": {"name": "Cat", "email": "cat@acme.test"}},
    {"engagementTeam": [{"name": "A", "login": "login3"}, {"name": "B", "login": "mosei"}]},
])
def test_every_legacy_shape_survives_get_then_patch(settings: dict) -> None:
    eng_id = _seed_raw(settings)
    got = call("GET", f"{BASE}/{eng_id}").json()["settings"]
    saved = _patch(eng_id, got)  # the frontend echoes GET back on every autosave
    assert saved.status_code == 200, saved.text
    again = saved.json()["settings"]
    assert again == call("GET", f"{BASE}/{eng_id}").json()["settings"]
    assert _patch(eng_id, again).status_code == 200  # and again, now from stored new-shape data
    team = again.get("engagementTeam", [])
    assert len({m["id"] for m in team}) == len(team)
    if "materialityThreshold" in settings:
        assert again["materialityThreshold"] == settings["materialityThreshold"]  # kept verbatim


def test_old_ui_save_of_legacy_team_is_accepted() -> None:
    eng_id = _seed_raw(LEGACY)
    assert _patch(eng_id, {"engagementTeam": LEGACY["engagementTeam"]}).status_code == 200


def test_legacy_reads() -> None:
    eng_id = _seed_raw(LEGACY)
    s = call("GET", f"{BASE}/{eng_id}").json()["settings"]
    team = s["engagementTeam"]
    assert "email" in team[0] and "email" not in team[1] and team[1]["login"] == "login3"  # username is no email
    assert len({m["id"] for m in team}) == 6  # duplicate logins still get distinct ids
    assert all(m["initialsDerived"] is True for m in team)
    assert s["clientContacts"][0]["name"] == "Cat"
    assert "materialityThresholdPct" not in s
    empty = _seed_raw({"clientContact": {"name": "", "email": ""}})
    assert call("GET", f"{BASE}/{empty}").json()["settings"]["clientContacts"] == []


def test_a_changed_legacy_entry_is_validated_but_the_others_are_not() -> None:
    eng_id = _seed_raw(LEGACY)
    got = call("GET", f"{BASE}/{eng_id}").json()["settings"]
    got["engagementTeam"][3]["email"] = "nope"
    assert _patch(eng_id, got).json()["detail"] == "team_email_invalid"
    got["engagementTeam"][3]["email"] = "twin@v.test"
    assert _patch(eng_id, got).status_code == 200
    got["materialityThreshold"] = "150%"  # the other legacy value is fine unchanged; changed to bad is not
    got["materialityThreshold"] = 150
    assert _patch(eng_id, got).json()["detail"] == "invalid_materiality"


def test_rename_follows_derived_initials_but_not_explicit_ones() -> None:
    eng_id = create()["id"]
    saved = _patch(eng_id, {"engagementTeam": [{"name": "Dana Reyes"},
                                               {"name": "Eli Fox", "initials": "EX"}]}).json()["settings"]
    team = saved["engagementTeam"]
    assert (team[0]["initials"], team[0]["initialsDerived"]) == ("DR", True)
    assert (team[1]["initials"], team[1]["initialsDerived"]) == ("EX", False)
    team[0]["name"], team[1]["name"] = "Mara Quinn", "Eli Gray"
    renamed = _patch(eng_id, {"engagementTeam": team}).json()["settings"]["engagementTeam"]
    assert (renamed[0]["initials"], renamed[0]["initialsDerived"]) == ("MQ", True)
    assert (renamed[1]["initials"], renamed[1]["initialsDerived"]) == ("EX", False)
    renamed[0]["initials"] = "ZZ"  # now set by hand
    hand = _patch(eng_id, {"engagementTeam": renamed}).json()["settings"]["engagementTeam"]
    assert (hand[0]["initials"], hand[0]["initialsDerived"]) == ("ZZ", False)


def test_unicode_initials() -> None:
    eng_id = create()["id"]
    members = [{"name": "Łukasz Ørsted"}, {"name": "李雷"}, {"name": "A B", "initials": "ł.ø."}]
    team = _patch(eng_id, {"engagementTeam": members}).json()["settings"]["engagementTeam"]
    assert [m["initials"] for m in team] == ["ŁØ", "李", "ŁØ"]


def test_old_ui_save_keeps_the_contact_list() -> None:
    eng_id = create()["id"]
    saved = _patch(eng_id, {"clientContacts": [_contact(1), _contact(2)]}).json()["settings"]
    ids = [c["id"] for c in saved["clientContacts"]]
    # Old UI: sends clientContact only, edited.
    edited = {"name": "Contact 1 renamed", "email": "c1@client.test"}
    old = _patch(eng_id, {"clientContact": edited}).json()["settings"]
    assert [c["id"] for c in old["clientContacts"]] == ids and len(old["clientContacts"]) == 2
    assert old["clientContacts"][0]["name"] == "Contact 1 renamed"
    # Old UI: entry 0 may not take contact 2's email.
    clash = _patch(eng_id, {"clientContact": {"name": "X", "email": "C2@client.test"}})
    assert clash.status_code == 422 and clash.json()["detail"] == "contact_email_duplicate"
    # Old UI sends neither key.
    none = _patch(eng_id, {"scopeBoundaryStatement": "x"}).json()["settings"]
    assert [c["id"] for c in none["clientContacts"]] == ids and none["clientContact"]["email"] == "c1@client.test"


def test_size_cap_counts_what_is_stored() -> None:
    eng_id = create()["id"]
    contacts = [{"name": "n" * 120, "email": f"p{n}@client.test", "company": "x" * 120, "title": "t" * 120,
                 "phone": "9" * 120} for n in range(25)]
    sent = len(json.dumps({"clientContacts": contacts}))
    # Fits as sent, but the 25 ids and the mirror added on save push it over the cap.
    response = _patch(eng_id, {"clientContacts": contacts, "scopeBoundaryStatement": "y" * (64 * 1024 - sent - 100)})
    assert response.status_code == 422 and response.json()["detail"] == "settings_too_large"
