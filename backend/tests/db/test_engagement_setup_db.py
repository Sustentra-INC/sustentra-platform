"""BE-1: engagement setup v2 (contacts, team, materiality) through the real app.

Needs TEST_DATABASE_URL and TEST_APP_DATABASE_URL (see test_engagements.py, whose seed and helpers it reuses).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from backend.tests.db.test_engagements import (  # noqa: F401
    A_ADMIN, A_MEMBER, B_MEMBER, BASE, SETUP, _admin, call, create, pytestmark, seeded,
)


def _patch(engagement_id: str, settings: dict, token: str = "a_member") -> Any:
    return call("PATCH", f"{BASE}/{engagement_id}", token, {"settings": settings})


def _contact(n: int = 1, **extra: Any) -> dict:
    return {"name": f"Contact {n}", "email": f"c{n}@client.test", **extra}


def test_contacts_and_team_round_trip_with_stable_ids() -> None:
    asyncio.run(_admin("UPDATE users SET first_name = 'Dana', last_name = 'Reyes' WHERE id = $1", A_MEMBER))
    eng = create()
    sent = {"clientContacts": [_contact(1, company="Acme", title="CFO", phone="+1 555"), _contact(2)],
            "engagementTeam": [{"name": "Dana Reyes", "initials": "d.r.", "title": "Lead", "email": "Dana@V.test",
                                "userId": str(A_MEMBER)}]}
    saved = _patch(eng["id"], sent)
    assert saved.status_code == 200, saved.text
    s = saved.json()["settings"]
    contacts, team = s["clientContacts"], s["engagementTeam"]
    assert [c["email"] for c in contacts] == ["c1@client.test", "c2@client.test"]
    assert all(len(c["id"]) == 32 for c in contacts) and contacts[0]["id"] != contacts[1]["id"]
    assert contacts[0]["company"] == "Acme" and "company" not in contacts[1]
    assert s["clientContact"] == {"name": "Contact 1", "email": "c1@client.test", "company": "Acme",
                                  "title": "CFO", "phone": "+1 555"}  # first contact mirrored, no id
    assert team[0]["initials"] == "DR" and team[0]["email"] == "dana@v.test" and team[0]["userId"] == str(A_MEMBER)
    # Save the GET back (what the UI does): ids stay, a new entry gets a new id, derived fields are tolerated.
    got = call("GET", f"{BASE}/{eng['id']}").json()["settings"]
    again = _patch(eng["id"], {**got, "clientContacts": [*got["clientContacts"], _contact(3)]}).json()["settings"]
    assert [c["id"] for c in again["clientContacts"][:2]] == [c["id"] for c in contacts]
    assert again["clientContacts"][2]["id"] not in {c["id"] for c in contacts}
    assert again["engagementTeam"][0]["id"] == team[0]["id"]


def test_a_picked_members_name_cannot_be_typed_over() -> None:
    """A member picked from the company's people carries their account: another name on that account would put
    one person's initials on another's sign-off. Remove the row and pick again to change the person."""

    asyncio.run(_admin("UPDATE users SET first_name = 'Dana', last_name = 'Reyes' WHERE id = $1", A_MEMBER))
    eng = create()
    picked = {"name": "Dana Reyes", "login": "member@acme.test", "email": "member@acme.test", "userId": str(A_MEMBER)}
    # typed over before the first save
    response = _patch(eng["id"], {"engagementTeam": [{**picked, "name": "Sam Poe"}]})
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "team_name_invalid",
                               "entry": {"list": "engagementTeam", "index": 0, "id": None}}
    saved = _patch(eng["id"], {"engagementTeam": [picked]}).json()["settings"]["engagementTeam"][0]
    # typed over after it, with the account kept, dropped, or dropped together with the row's id
    without_user = {k: v for k, v in saved.items() if k != "userId"}
    for entry in ({**saved, "name": "Sam Poe"}, {**without_user, "name": "Sam Poe"},
                  {k: v for k, v in {**without_user, "name": "Sam Poe"}.items() if k != "id"}):
        response = _patch(eng["id"], {"engagementTeam": [entry]})
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == "team_name_invalid"
    # the rest of the row is still editable, and so is a typed member's name
    typed = {"name": "Typed Person", "login": "login1"}
    ok = _patch(eng["id"], {"engagementTeam": [{**saved, "title": "Lead", "initials": "DX"}, typed]})
    assert ok.status_code == 200, ok.text
    first, second = ok.json()["settings"]["engagementTeam"]
    assert (first["name"], first["title"], first["initials"]) == ("Dana Reyes", "Lead", "DX")
    renamed = _patch(eng["id"], {"engagementTeam": [first, {**second, "name": "Another Name"}]})
    assert renamed.status_code == 200, renamed.text
    # the account's own new name is taken when the person is picked again
    asyncio.run(_admin("UPDATE users SET last_name = 'Reyes-Lee' WHERE id = $1", A_MEMBER))
    again = _patch(eng["id"], {"engagementTeam": [{**picked, "name": "Dana Reyes-Lee"}]})
    assert again.status_code == 200, again.text


def test_old_client_contact_is_read_as_a_list_with_a_stable_id() -> None:
    eng = create(settings={"clientContact": {"name": "Cat", "email": "cat@acme.test", "company": "Acme Foods"}})
    first = call("GET", f"{BASE}/{eng['id']}").json()["settings"]
    second = call("GET", f"{BASE}/{eng['id']}").json()["settings"]
    assert first["clientContacts"][0]["email"] == "cat@acme.test" and len(first["clientContacts"][0]["id"]) == 32
    assert first["clientContacts"] == second["clientContacts"]
    # Writing the old key alone still works and leaves clientContacts to be derived.
    saved = _patch(eng["id"], {"clientContact": {"name": "Dee", "email": "dee@acme.test"}}).json()["settings"]
    assert saved["clientContact"]["name"] == "Dee" and saved["clientContacts"][0]["name"] == "Dee"
    # Writing the list replaces the mirror.
    saved = _patch(eng["id"], {"clientContacts": [_contact(7)]}).json()["settings"]
    assert saved["clientContact"]["email"] == "c7@client.test"
    # An empty list clears both.
    cleared = _patch(eng["id"], {"clientContacts": []}).json()["settings"]
    assert cleared["clientContacts"] == [] and "clientContact" not in cleared


def test_old_team_shape_is_read_with_email_and_initials_and_still_saves() -> None:
    old = [{"name": "Dana Reyes", "login": "dana@verifier.test"}, {"name": "M. Osei", "login": "mosei"}]
    eng = create(settings={"engagementTeam": old})
    team = call("GET", f"{BASE}/{eng['id']}").json()["settings"]["engagementTeam"]
    assert (team[0]["email"], team[0]["initials"]) == ("dana@verifier.test", "DR")
    assert team[1]["initials"] == "MO" and team[1]["login"] == "mosei"  # a username login stays as it is
    assert team[0]["id"] == call("GET", f"{BASE}/{eng['id']}").json()["settings"]["engagementTeam"][0]["id"]
    saved = _patch(eng["id"], {"engagementTeam": old}).json()["settings"]["engagementTeam"]  # old write
    assert saved[0]["initials"] == "DR" and saved[0]["login"] == "dana@verifier.test"
    assert saved[0]["id"] == team[0]["id"]  # the old UI's save keeps the ids


@pytest.mark.parametrize("contacts,code", [
    ([_contact(1), {"name": "Dup", "email": "C1@CLIENT.test"}], "contact_email_duplicate"),
    ([_contact(n) for n in range(26)], "too_many_contacts"),
    ([{"name": "", "email": "a@b.test"}], "contact_name_required"),
    ([{"name": "   ", "email": "a@b.test"}], "contact_name_required"),
    ([{"name": "x" * 121, "email": "a@b.test"}], "contact_name_invalid"),
    ([{"email": "a@b.test"}], "contact_name_required"),
    ([{"name": "A", "email": ""}], "contact_email_invalid"),
    ([{"name": "A", "email": "not-an-email"}], "contact_email_invalid"),
    ([{"name": "A", "email": 5}], "contact_email_invalid"),
    ([{"name": "A", "email": "a@b.test", "phone": "9" * 121}], "contact_field_invalid"),
    ([{"name": "A", "email": "a@b.test", "company": ["x"]}], "contact_field_invalid"),
    ([{"name": "A", "email": "a@b.test", "id": "not-an-id"}], "contact_id_invalid"),
    ([{"name": "A", "email": "a@b.test", "id": "a" * 32}, {"name": "B", "email": "b@b.test", "id": "a" * 32}],
     "contact_id_invalid"),
    (["nope"], "contacts_invalid"),
    ("x", "contacts_invalid"),
])
def test_contact_validation(contacts: Any, code: str) -> None:
    eng = create()
    response = _patch(eng["id"], {"clientContacts": contacts})
    assert response.status_code == 422 and response.json()["detail"] == code, response.text
    created = call("POST", BASE, body={"name": "n", "settings": {"clientContacts": contacts}})
    assert created.status_code == 422 and created.json()["detail"] == code
    assert "clientContacts" not in call("GET", f"{BASE}/{eng['id']}").json()["settings"]  # nothing was saved


def test_25_contacts_and_unicode_names_are_fine() -> None:
    eng = create()
    contacts = [_contact(n) for n in range(24)] + [{"name": "Zoë Müller-Łukasiewicz 李雷", "email": "ZOE@Client.test"}]
    saved = _patch(eng["id"], {"clientContacts": contacts})
    assert saved.status_code == 200, saved.text
    last = saved.json()["settings"]["clientContacts"][-1]
    assert last["name"] == "Zoë Müller-Łukasiewicz 李雷" and last["email"] == "zoe@client.test"


@pytest.mark.parametrize("entry,code", [
    ({"name": "A B", "initials": "J3"}, "team_initials_invalid"),
    ({"name": "A B", "initials": "ABCDE"}, "team_initials_invalid"),
    ({"name": "A B", "initials": "A-B"}, "team_initials_invalid"),
    ({"name": "123", "initials": ""}, "team_initials_required"),
    ({"name": "123"}, "team_initials_required"),
    ({"name": "", "initials": "AB"}, "team_name_required"),
    ({"initials": "AB"}, "team_name_required"),
    ({"name": "A B", "initials": "AB", "email": "nope"}, "team_email_invalid"),
    ({"name": "A B", "initials": "AB", "title": "t" * 81}, "team_title_invalid"),
    ({"name": "A B", "initials": "AB", "userId": str(B_MEMBER)}, "team_user_not_in_org"),
    ({"name": "A B", "initials": "AB", "userId": str(uuid.uuid4())}, "team_user_not_in_org"),
    ({"name": "A B", "initials": "AB", "userId": "garbage"}, "team_user_not_in_org"),
    ({"name": "A B", "initials": "AB", "userId": 7}, "team_user_not_in_org"),
    ({"name": "A B", "initials": "AB", "id": "zz"}, "team_id_invalid"),
])
def test_team_validation(entry: dict, code: str) -> None:
    eng = create()
    response = _patch(eng["id"], {"engagementTeam": [entry]})
    assert response.status_code == 422 and response.json()["detail"] == code, response.text
    assert _patch(eng["id"], {"engagementTeam": [{"name": "Ok", "initials": "OK"}] * 51}).json()["detail"] \
        == "too_many_team_members"
    assert _patch(eng["id"], {"engagementTeam": "x"}).json()["detail"] == "team_invalid"


def test_team_user_must_be_active() -> None:
    eng = create()
    asyncio.run(_admin("UPDATE users SET status = 'suspended' WHERE id = $1", A_ADMIN))
    response = _patch(eng["id"], {"engagementTeam": [{"name": "A B", "initials": "AB", "userId": str(A_ADMIN)}]})
    assert response.status_code == 422 and response.json()["detail"] == "team_user_not_in_org"


@pytest.mark.parametrize("raw,stored,pct", [
    (5, "5%", 5.0), ("5%", "5%", 5.0), ("5", "5%", 5.0), (" 7.5 % ", "7.5%", 7.5), (0.0001, "0.0001%", 0.0001),
    (100, "100%", 100.0), ("10.50", "10.5%", 10.5), (2.25, "2.25%", 2.25),
])
def test_materiality_is_stored_as_percent_text(raw: Any, stored: str, pct: float) -> None:
    eng = create()
    saved = _patch(eng["id"], {"materialityThreshold": raw})
    assert saved.status_code == 200, saved.text
    s = call("GET", f"{BASE}/{eng['id']}").json()["settings"]
    assert s["materialityThreshold"] == stored and s["materialityThresholdPct"] == pct
    assert asyncio.run(_admin("SELECT settings->>'materialityThreshold' AS m FROM engagements"))[0]["m"] == stored
    assert _patch(eng["id"], s).status_code == 200  # echoing the derived field back is accepted and dropped
    stored_row = asyncio.run(_admin("SELECT settings ? 'materialityThresholdPct' AS has FROM engagements"))
    assert stored_row[0]["has"] is False


@pytest.mark.parametrize("raw", ["abc", -1, "-1", 0, "0%", 101, "101%", 0.00001, "5.12345", True, [5], {"a": 1},
                                 "5%%", "1e2", "100.0001"])
def test_materiality_rejects_bad_values(raw: Any) -> None:
    eng = create()
    response = _patch(eng["id"], {"materialityThreshold": raw})
    assert response.status_code == 422 and response.json()["detail"] == "invalid_materiality", response.text


def test_huge_payload_is_still_capped() -> None:
    eng = create()
    big = [{"name": f"Person {n}", "email": f"p{n}@client.test", "company": "x" * 120} for n in range(25)]
    response = _patch(eng["id"], {"clientContacts": big, "scopeBoundaryStatement": "y" * (64 * 1024)})
    assert response.status_code == 422
    assert _patch(eng["id"], {"clientContacts": big}).status_code == 200  # 25 full contacts fit under the cap


def test_other_org_cannot_touch_contacts_or_team() -> None:
    eng = create()
    sent = {"clientContacts": [_contact(1)], "engagementTeam": [{"name": "A B", "initials": "AB"}]}
    assert _patch(eng["id"], sent, "b_member").status_code == 404
    assert call("GET", f"{BASE}/{eng['id']}", "b_member").status_code == 404
    assert "clientContacts" not in call("GET", f"{BASE}/{eng['id']}").json()["settings"]


def test_changed_keys_are_audited_without_values() -> None:
    eng = create()
    _patch(eng["id"], {**SETUP, "clientContacts": [_contact(1)], "materialityThreshold": "5%"})
    rows = asyncio.run(_admin(
        "SELECT metadata FROM audit_logs WHERE event_type = 'engagement_updated' AND target_id = $1", eng["id"]))
    meta = str(rows[0]["metadata"])
    assert "changedKeys" in meta and "clientContacts" in meta and "materialityThreshold" in meta
    assert "c1@client.test" not in meta and "5%" not in meta
    assert "facilities" not in meta and "assuranceLevel" not in meta  # unchanged keys are not listed


def test_create_validates_and_issues_ids() -> None:
    eng = create(settings={"clientContacts": [_contact(1)], "materialityThreshold": 5})
    assert len(eng["settings"]["clientContacts"][0]["id"]) == 32
    assert eng["settings"]["materialityThreshold"] == "5%"
    bad = call("POST", BASE, body={"name": "n", "settings": {"materialityThreshold": "abc"}})
    assert bad.status_code == 422 and bad.json()["detail"] == "invalid_materiality"


def test_422_names_the_contact_entry() -> None:
    """DA-9: ``detail`` is unchanged; ``entry`` says which row of the sent list it is about."""

    eng = create()
    ok = _patch(eng["id"], {"clientContacts": [_contact(1)]}).json()["settings"]["clientContacts"][0]
    bad_id = "b" * 32
    sent = [ok, _contact(2), {"id": bad_id, "name": "", "email": "x@client.test"}]
    response = _patch(eng["id"], {"clientContacts": sent})
    assert response.status_code == 422
    assert response.json() == {"detail": "contact_name_required",
                               "entry": {"list": "clientContacts", "index": 2, "id": bad_id}}
    # no id sent: the index alone points at the row
    response = _patch(eng["id"], {"clientContacts": [ok, {"name": "N", "email": "nope"}]})
    assert response.json() == {"detail": "contact_email_invalid",
                               "entry": {"list": "clientContacts", "index": 1, "id": None}}
    # a repeated email is about the row that was added or changed
    response = _patch(eng["id"], {"clientContacts": [ok, {"name": "Twin", "email": ok["email"].upper()}]})
    assert response.json() == {"detail": "contact_email_duplicate",
                               "entry": {"list": "clientContacts", "index": 1, "id": None}}
    # a repeated id points at the second use
    response = _patch(eng["id"], {"clientContacts": [ok, {**_contact(3), "id": ok["id"]}]})
    assert response.json()["detail"] == "contact_id_invalid" and response.json()["entry"]["index"] == 1
    # a problem with the whole list has no entry
    assert _patch(eng["id"], {"clientContacts": "x"}).json() == {"detail": "contacts_invalid"}
    assert "entry" not in _patch(eng["id"], {"clientContacts": [_contact(n) for n in range(26)]}).json()
    # create names it too; other settings' codes stay plain
    created = call("POST", BASE, body={"name": "n", "settings": {"clientContacts": [_contact(1), {"name": "A"}]}})
    assert created.status_code == 422 and created.json()["entry"]["index"] == 1
    assert _patch(eng["id"], {"materialityThreshold": "abc"}).json() == {"detail": "invalid_materiality"}
    assert "clientContacts" in call("GET", f"{BASE}/{eng['id']}").json()["settings"]  # the good save is untouched
    assert len(call("GET", f"{BASE}/{eng['id']}").json()["settings"]["clientContacts"]) == 1


def test_422_names_the_team_entry_including_the_org_check() -> None:
    eng = create()
    good = {"name": "Ok Person", "initials": "OP"}
    response = _patch(eng["id"], {"engagementTeam": [good, {"name": "A B", "initials": "J3"}]})
    assert response.json() == {"detail": "team_initials_invalid",
                               "entry": {"list": "engagementTeam", "index": 1, "id": None}}
    tid = "c" * 32
    response = _patch(eng["id"], {"engagementTeam": [good, {"id": tid, "name": "", "initials": "AB"}]})
    assert response.json() == {"detail": "team_name_required",
                               "entry": {"list": "engagementTeam", "index": 1, "id": tid}}
    # the user-in-org check runs after validation and still names the row
    response = _patch(eng["id"], {"engagementTeam": [good, {"name": "Other", "initials": "OT", "userId": str(B_MEMBER)}]})
    assert response.json() == {"detail": "team_user_not_in_org",
                               "entry": {"list": "engagementTeam", "index": 1, "id": None}}
    response = _patch(eng["id"], {"engagementTeam": [{"name": "A", "initials": "A", "userId": "garbage"}]})
    assert response.json()["entry"] == {"list": "engagementTeam", "index": 0, "id": None}
    assert _patch(eng["id"], {"engagementTeam": "x"}).json() == {"detail": "team_invalid"}


def test_422_entry_does_not_cross_orgs() -> None:
    eng = create()
    response = _patch(eng["id"], {"clientContacts": [{"name": "A", "email": "bad"}]}, "b_member")
    assert response.status_code == 404 and "entry" not in response.json()


def test_a_rejected_body_keeps_the_standard_validation_array_without_entry() -> None:
    eng = create()
    response = call("PATCH", f"{BASE}/{eng['id']}", "a_member", {"name": 5})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list) and "entry" not in response.json()


def _member(user_id: uuid.UUID, email: str) -> dict:
    return {"name": email, "login": email, "email": email, "userId": str(user_id)}


def test_the_api_cannot_rename_a_picked_person_by_another_route() -> None:
    """Open flag 214: dropping userId (and the id and login), a second row with their email, another person's userId."""

    asyncio.run(_admin("UPDATE users SET first_name = 'Dana', last_name = 'Reyes' WHERE id = $1", A_MEMBER))
    asyncio.run(_admin("UPDATE users SET first_name = 'Ana', last_name = 'Admin' WHERE id = $1", A_ADMIN))
    eng = create()
    picked = {**_member(A_MEMBER, "member@acme.test"), "name": "Dana Reyes"}
    saved = _patch(eng["id"], {"engagementTeam": [picked]}).json()["settings"]["engagementTeam"][0]
    typed = {"name": "Sam Poe", "email": "Member@acme.test"}
    for team in ([typed],  # no userId, no id, no login
                 [typed, saved], [saved, typed], [saved, {**typed, "name": "Dana Reyes"}],
                 [{**saved, "name": "Ana Admin", "userId": str(A_ADMIN)}]):  # another account on this sign-in
        response = _patch(eng["id"], {"engagementTeam": team})
        assert response.status_code == 422, (team, response.text)
        assert response.json()["detail"] == "team_name_invalid"
    # the userId dropped with the name kept stays tied, so a second save cannot rename it either
    dropped = _patch(eng["id"], {"engagementTeam": [{k: v for k, v in saved.items() if k != "userId"}]})
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["settings"]["engagementTeam"][0]["userId"] == str(A_MEMBER)
    # removing the row and picking someone else is how the person is changed
    other = {**_member(A_ADMIN, "admin@acme.test"), "name": "Ana Admin"}
    changed = _patch(eng["id"], {"engagementTeam": [other]})
    assert changed.status_code == 200, changed.text
