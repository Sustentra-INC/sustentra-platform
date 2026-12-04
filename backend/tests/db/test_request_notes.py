# ruff: noqa: F811
"""DA-1: a team-only note on a request (comment ``target_type`` ``request``), through the real app and Postgres.

The comments rules (versions, tombstones, audit, guards) are the real ones; this file covers what is new: the key
must be a request of this engagement, the summary counts it, and a client user can neither read nor write it.

Needs TEST_DATABASE_URL (owner) and TEST_APP_DATABASE_URL (app_user); skipped locally without them.
"""

from __future__ import annotations

from typing import Any

from backend.tests.db.test_client_portal import (
    DANA,
    PORTAL,
    engagement_with_contacts,
    invited_client,
    portal_requests,
    req,
)
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    BASE,
    call,
    create,
    pytestmark,
    seeded,
)
from backend.tests.db.test_request_replies import raise_and_send, uploads  # noqa: F401 - autouse fixture

SECRET = "TEAM-ONLY-NOTE-ZEBRA-9921"


def note(eid: str, key: str = "ASK-1", body: str = "Chase the plant manager", token: str = "a_member") -> Any:
    return call("POST", f"{BASE}/{eid}/comments", token, {"target_type": "request", "target_key": key, "body": body})


def test_a_note_on_a_draft_and_on_a_sent_request_lists_summarises_and_edits() -> None:
    eid = create()["id"]
    raise_and_send(eid, "ASK-1", send=False)  # a draft
    raise_and_send(eid, "ASK-2")  # sent
    for key in ("ASK-1", "ASK-2"):
        made = note(eid, key)
        assert made.status_code == 201, made.text
        assert (made.json()["target_type"], made.json()["target_key"]) == ("request", key)
    listed = call("GET", f"{BASE}/{eid}/comments?target_type=request&target_key=ASK-2", "a_member").json()
    assert [c["body"] for c in listed["items"]] == ["Chase the plant manager"] and listed["total"] == 1
    summary = call("GET", f"{BASE}/{eid}/comments/summary", "a_member").json()["items"]
    assert {(i["target_type"], i["target_key"], i["count"]) for i in summary} == {
        ("request", "ASK-1", 1), ("request", "ASK-2", 1)}
    first = listed["items"][0]["id"]
    edited = call("PATCH", f"{BASE}/{eid}/comments/{first}", "a_member", {"body": "Done: plant manager replied"})
    assert edited.status_code == 200 and edited.json()["edited"] is True
    assert call("DELETE", f"{BASE}/{eid}/comments/{first}", "a_member").status_code == 200
    gone = call("GET", f"{BASE}/{eid}/comments/summary", "a_member").json()["items"]
    assert {(i["target_key"]) for i in gone} == {"ASK-1"}  # a deleted note is not counted


def test_a_resolved_or_withdrawn_request_still_takes_a_note() -> None:
    eid = create()["id"]
    raise_and_send(eid, "ASK-1")
    raise_and_send(eid, "ASK-2")
    assert call("POST", f"{BASE}/{eid}/requests/ASK-1/resolve", "a_member", {}).status_code == 200
    assert call("POST", f"{BASE}/{eid}/requests/ASK-2/withdraw", "a_member", {"reason": "duplicate"}).status_code == 200
    assert note(eid, "ASK-1").status_code == 201 and note(eid, "ASK-2").status_code == 201


def test_the_request_must_exist_in_this_engagement_and_org() -> None:
    mine = create()["id"]
    elsewhere = create()["id"]
    theirs = create("b_member")["id"]
    raise_and_send(elsewhere, "ASK-ELSEWHERE")
    raise_and_send(theirs, "ASK-THEIRS", token="b_member")
    for key in ("ASK-MISSING", "ASK-ELSEWHERE", "ASK-THEIRS", "x" * 150, "1", "a:b.c-d_e"):
        response = note(mine, key)
        assert response.status_code == 404 and response.json() == {"detail": "request_not_found"}, key
    # another org's engagement is the engagement's 404, never a hint about the request
    other = note(theirs, "ASK-THEIRS")
    assert other.status_code == 404 and other.json() == {"detail": "engagement_not_found"}
    assert call("GET", f"{BASE}/{mine}/comments", "a_member").json()["items"] == []


def test_hostile_keys_and_bodies_are_structured_errors_never_500() -> None:
    eid = create()["id"]
    raise_and_send(eid, "ASK-1")
    for key in ("", " ", "../ASK-1", "ASK 1", "ASK-1\n", "demande-é", "💥", "a" * 201):
        response = note(eid, key)
        assert response.status_code == 422 and response.json() == {"detail": "invalid_target_key"}, key
    for body in ("", "   ", "x" * 5001):
        assert note(eid, body=body).status_code == 422, body[:5]
    unicode = note(eid, body="Écrire à l'usine 🌍 «urgent»")
    assert unicode.status_code == 201 and unicode.json()["body"] == "Écrire à l'usine 🌍 «urgent»"


def test_a_double_submit_is_one_note_and_an_archived_engagement_is_read_only() -> None:
    eid = create()["id"]
    raise_and_send(eid, "ASK-1")
    first, again = note(eid), note(eid)
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert call("PATCH", f"{BASE}/{eid}", "a_member", {"status": "archived"}).status_code == 200
    blocked = note(eid, body="after archive")
    assert blocked.status_code == 409 and blocked.json() == {"detail": "engagement_archived"}
    assert len(call("GET", f"{BASE}/{eid}/comments", "a_member").json()["items"]) == 1


def test_a_provider_admin_reads_but_cannot_write_a_request_note() -> None:
    eid = create()["id"]
    raise_and_send(eid, "ASK-1")
    assert note(eid, token="provider").status_code == 403
    assert note(eid).status_code == 201
    assert len(call("GET", f"{BASE}/{eid}/comments?target_type=request", "provider").json()["items"]) == 1


def test_a_note_never_reaches_a_client_and_a_client_cannot_use_the_comment_routes() -> None:
    eid, ids = engagement_with_contacts()
    raise_and_send(eid, "ASK-1")
    made = note(eid, body=SECRET)
    assert made.status_code == 201, made.text
    token = invited_client(eid, ids[DANA["email"]])
    reply = req("POST", f"{PORTAL}/engagements/{eid}/requests/ASK-1/replies", token, data={"body": "ok"})
    seen = [
        req("GET", f"{PORTAL}/engagements", token),
        portal_requests(eid, token),
        req("GET", f"{PORTAL}/engagements/{eid}/requests/ASK-1/thread", token),
        reply,
    ]
    for response in seen:
        assert response.status_code in (200, 201) and SECRET not in response.text
        assert "comment" not in response.text.lower()
    cid = made.json()["id"]
    for method, path in (
        ("GET", f"{BASE}/{eid}/comments"),
        ("GET", f"{BASE}/{eid}/comments?target_type=request&target_key=ASK-1"),
        ("GET", f"{BASE}/{eid}/comments/summary"),
        ("GET", f"{BASE}/{eid}/comments/{cid}/versions"),
        ("PATCH", f"{BASE}/{eid}/comments/{cid}"),
        ("DELETE", f"{BASE}/{eid}/comments/{cid}"),
    ):
        response = req(method, path, token, body={"body": "x"} if method == "PATCH" else None)
        assert response.status_code == 404, (method, path, response.status_code)
        assert SECRET not in response.text
    posted = req("POST", f"{BASE}/{eid}/comments", token,
                 body={"target_type": "request", "target_key": "ASK-1", "body": "client note"})
    assert posted.status_code == 404
    assert len(call("GET", f"{BASE}/{eid}/comments", "a_member").json()["items"]) == 1  # nothing was written
    # the team's own view of the request carries no note either: the request payload is untouched by a note
    asks = call("GET", f"{BASE}/{eid}/requests", "a_member")
    assert SECRET not in asks.text
