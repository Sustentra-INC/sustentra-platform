# ruff: noqa: F811
"""BE-10: request notifications, through the real app and Postgres RLS.

Who gets what for each event, never the author, a client without portal access gets nothing, the follow-up rate
limit, an email failure never fails the action, the engagement's activity view, the client's own notifications, and
another org's ids answering 404.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

from backend.app.core import db
from backend.app.services import client_portal_service as portal
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    DANA,
    MAIL_FAILS,
    MAILS,
    PORTAL,
    SAM,
    _send,
    A_ADMIN,
    A_MEMBER,
    APP_URL,
    BASE,
    ORG_A,
    ORG_B,
    asyncpg,
    clear_mail,
    create,
    engagement_with_contacts,
    invite_url,
    invited_client,
    pdf_file,
    pytestmark,
    raise_and_send,
    req,
    rows,
    seeded,
    session_for,
    uploads,
)

COLLEAGUE = uuid.UUID("aaaaaaaa-3333-0000-0000-0000000000e1")  # org A member, put on the engagement
OUTSIDER = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")  # org A member, NOT on the engagement
ORG = f"/api/v1/orgs/{ORG_A}/notifications"


def seed_people() -> None:
    rows("INSERT INTO users (id, org_id, email, role, first_name, last_name) VALUES "
         "($1, $3, 'colleague@acme.test', 'org_member', 'Casey', 'Lee'), "
         "($2, $3, 'outsider@acme.test', 'org_member', 'Olive', 'Park')", COLLEAGUE, OUTSIDER, ORG_A)
    session_for("colleague@acme.test", "colleague")
    session_for("outsider@acme.test", "outsider")


def scene(*, client: bool = True, send: bool = True, tag: tuple[str, ...] = ("dana",), assign: bool = True
          ) -> tuple[str, dict[str, str], str | None]:
    """An engagement made by a_member (so a member) with Casey on it, contacts Dana and Sam, and one request ASK-1
    tagged to Dana. Returns (engagement, contact ids, Dana's session or None)."""

    seed_people()
    engagement, ids = engagement_with_contacts()
    assert req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(COLLEAGUE)}).status_code == 201
    raise_and_send(engagement, "ASK-1", send=False)
    people: dict[str, Any] = {}
    if assign:
        people["assignees"] = [str(COLLEAGUE)]
    if tag:
        people["client_contacts"] = [ids[DANA["email"]] if t == "dana" else ids[SAM["email"]] for t in tag]
    if people:
        done = req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member", body=people)
        assert done.status_code == 200, done.text
    token = invited_client(engagement, ids[DANA["email"]]) if client else None
    MAILS.clear()
    if send:
        sent = req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ["ASK-1"]})
        assert sent.status_code == 200, sent.text
    return engagement, ids, token


def kinds(token: str, path: str = ORG) -> list[str]:
    response = req("GET", path, token)
    assert response.status_code == 200, response.text
    return [n["kind"] for n in response.json()["items"]]


def portal_kinds(token: str) -> list[str]:
    return kinds(token, f"{PORTAL}/notifications")


def emails_to(address: str) -> list[dict[str, Any]]:
    return [v for template, to, v in MAILS if to == address and template == "request_notice"]


def post_follow_up(engagement: str, token: str = "a_member", body: Any = None) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", token, body=body)


# --- assign and tag ---------------------------------------------------------------------------

def test_assigning_at_create_tells_the_assignee_and_never_the_author() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    assert req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(COLLEAGUE)}).status_code == 201
    body = {"id": "ASK-9", "type": "clarify", "whatIsNeeded": "Explain the gap",
            "source": {"origin": "requests_tab", "itemLabel": "August gap"},
            "assignees": [str(COLLEAGUE), str(A_MEMBER), str(COLLEAGUE)],  # the author and a duplicate
            "client_contacts": [ids[DANA["email"]]]}
    made = req("POST", f"{BASE}/{engagement}/requests", "a_member", body=body)
    assert made.status_code == 201, made.text
    assert made.json()["assignees"] == [str(COLLEAGUE), str(A_MEMBER)]  # deduplicated, order kept
    assert made.json()["client_contacts"] == [ids[DANA["email"]]]

    assert kinds("colleague") == ["request_assigned"]
    assert kinds("a_member") == []  # an assignee who is the author is not told
    (note,) = req("GET", ORG, "colleague").json()["items"]
    assert note["title"].startswith("Member") or "assigned you a request" in note["title"]
    assert note["engagement_id"] == engagement and note["ask_id"] == "ASK-9"
    (mail,) = emails_to("colleague@acme.test")
    assert "assigned you a request" in mail["headline"] and mail["detail"] == ""  # no request title in a team email
    assert "August gap" not in str(mail) and "Acme Foods" not in str(mail)
    assert rows("SELECT email_status FROM notifications")[0]["email_status"] == "sent"


def test_people_validation() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1", send=False)
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    dana = ids[DANA["email"]]
    invited_client(engagement, dana)
    client_id = rows("SELECT id FROM users WHERE role = 'client'")[0]["id"]
    for bad, code in (
        ({"assignees": [str(OUTSIDER)]}, "not_a_member"),  # an org member who is not on the engagement
        ({"assignees": [str(client_id)]}, "not_a_member"),  # a client user is not team
        ({"assignees": [str(uuid.uuid4())]}, "not_a_member"),  # nobody
        ({"assignees": ["not-a-uuid"]}, "not_a_member"),
        ({"assignees": ["‮" + "x" * 40]}, "not_a_member"),
        ({"assignees": [str(uuid.uuid4()) for _ in range(51)]}, "too_many_people"),
        ({"client_contacts": ["nope"]}, "unknown_contact"),
        ({"client_contacts": [dana, "c-" + "x" * 150]}, "unknown_contact"),
        ({"client_contacts": [f"{i}" for i in range(51)]}, "too_many_people"),
        ({}, "nothing_to_change"),
    ):
        response = req("PATCH", url, "a_member", body=bad)
        assert (response.status_code, response.json()) == (422, {"detail": code}), bad
    # a user of another organization is refused like a nobody (it does not say they exist)
    other = rows("SELECT id FROM users WHERE org_id = $1 LIMIT 1", ORG_B)[0]["id"]
    assert req("PATCH", url, "a_member", body={"assignees": [str(other)]}).json() == {"detail": "not_a_member"}
    # malformed bodies: structured 422, never a 500
    for bad_body in ({"assignees": "x"}, {"assignees": [1]}, {"assignees": None, "client_contacts": None},
                     {"unknown": 1}, {"assignees": [str(A_MEMBER)], "extra": []}, [], "x"):
        assert req("PATCH", url, "a_member", body=bad_body).status_code == 422, bad_body
    assert rows("SELECT count(*) AS n FROM notifications")[0]["n"] == 0  # nothing was written by any refusal
    # an admin can be an assignee without being on the engagement; clearing is allowed
    assert req("PATCH", url, "a_member", body={"assignees": [str(A_ADMIN)]}).status_code == 200
    cleared = req("PATCH", url, "a_member", body={"assignees": [], "client_contacts": []})
    assert cleared.status_code == 200 and cleared.json()["assignees"] == [] and cleared.json()["client_contacts"] == []
    # the same set again changes nothing and records nothing
    before = len(rows("SELECT 1 FROM audit_logs WHERE event_type = 'request_people_changed'"))
    assert req("PATCH", url, "a_member", body={"assignees": []}).status_code == 200
    assert len(rows("SELECT 1 FROM audit_logs WHERE event_type = 'request_people_changed'")) == before


def test_people_on_a_closed_request_and_other_orgs_and_archived_engagements() -> None:
    seed_people()
    engagement, _ = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member", body={}).status_code == 200
    assert req("PATCH", url, "a_member", body={"assignees": [str(A_MEMBER)]}).json() == {"detail": "request_closed"}
    assert req("PATCH", f"{BASE}/{engagement}/requests/NOPE/people", "a_member",
               body={"assignees": []}).json() == {"detail": "request_not_found"}
    # another org: 404 for every one of the three routes, whatever they send
    for method, tail, body in (("PATCH", "requests/ASK-1/people", {"assignees": []}),
                               ("POST", "requests/ASK-1/follow-up", {}), ("GET", "requests/activity", None)):
        response = req(method, f"{BASE}/{engagement}/{tail}", "b_member", body=body)
        assert (response.status_code, response.json()) == (404, {"detail": "engagement_not_found"}), tail
    assert req("PATCH", f"{BASE}/{uuid.uuid4()}/requests/ASK-1/people", "a_member",
               body={"assignees": []}).status_code == 404
    # archived engagement: 409, and a provider admin may not write
    assert req("PATCH", f"{BASE}/{engagement}", "a_member", body={"status": "archived"}).status_code == 200
    assert req("PATCH", url, "a_member", body={"assignees": []}).json() == {"detail": "engagement_archived"}
    assert post_follow_up(engagement).json() == {"detail": "engagement_archived"}
    assert req("PATCH", url, "provider", body={"assignees": []}).status_code in (403, 404)


def test_people_can_be_changed_later_and_only_the_new_ones_are_told() -> None:
    seed_people()
    engagement, _ = engagement_with_contacts()
    assert req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(COLLEAGUE)}).status_code == 201
    raise_and_send(engagement, "ASK-1", send=False)
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    assert req("PATCH", url, "a_member", body={"assignees": [str(COLLEAGUE)]}).status_code == 200
    assert req("PATCH", url, "a_member", body={"assignees": [str(COLLEAGUE), str(A_ADMIN)]}).status_code == 200
    assert kinds("colleague") == ["request_assigned"]  # not told twice
    assert kinds("a_admin") == ["request_assigned"]
    event = rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'request_people_changed' "
                 "ORDER BY created_at DESC LIMIT 1")[0]["m"]
    assert "Explain" not in event and "August" not in event and str(A_ADMIN) in event  # ids and counts only


# --- request_sent -----------------------------------------------------------------------------

def test_sending_tells_the_tagged_client_with_portal_access_and_nobody_else() -> None:
    engagement, ids, dana = scene(tag=("dana", "sam"))  # Sam is tagged too, but never invited
    assert dana is not None
    assert portal_kinds(dana) == ["request_sent"]
    (mail,) = emails_to(DANA["email"])
    assert mail["detail"] == "" and "Your audit team has sent you a request" in mail["headline"]  # no title: labels can hold file names
    assert mail["link"].endswith(f"/portal?e={engagement}&ask=ASK-1")
    assert "Please explain" not in str(mail) and "Acme Foods" not in str(mail)  # the title, never the text or a value
    assert emails_to(SAM["email"]) == []
    assert rows("SELECT count(*) AS n FROM users WHERE email = $1", SAM["email"])[0]["n"] == 0
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'request_sent'")[0]["n"] == 1
    assert "request_sent" not in kinds("a_member") + kinds("colleague")


def test_a_client_who_has_not_signed_up_or_was_revoked_gets_nothing() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1", send=False)
    dana = ids[DANA["email"]]
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [dana]}).status_code == 200
    assert req("POST", invite_url(engagement, dana)).status_code == 201  # invited, has not accepted: no portal yet
    assert req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ["ASK-1"]}).status_code == 200
    assert rows("SELECT count(*) AS n FROM notifications")[0]["n"] == 0 and emails_to(DANA["email"]) == []
    token = invited_client(engagement, dana)  # accepts the invite
    assert post_follow_up(engagement).json()["notified"] == 1
    assert portal_kinds(token) == ["request_follow_up"]
    assert req("DELETE", invite_url(engagement, dana, "access")).status_code == 204  # revoked
    again = req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", "a_member", body={})
    assert again.status_code == 429  # the hour has not passed; the point is below
    rows("UPDATE audit_logs SET created_at = now() - interval '2 hours' WHERE event_type = 'request_follow_up'")
    ok = post_follow_up(engagement)
    assert ok.status_code == 201 and ok.json()["notified"] == 0  # the reply is there, nobody was told
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'request_follow_up'")[0]["n"] == 1


def test_one_email_for_several_requests_sent_together() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    for key in ("ASK-1", "ASK-2", "ASK-3"):
        raise_and_send(engagement, key, send=False)
        assert req("PATCH", f"{BASE}/{engagement}/requests/{key}/people", "a_member",
                   body={"client_contacts": [ids[DANA["email"]]]}).status_code == 200
    MAILS.clear()
    sent = req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ["ASK-1", "ASK-2", "ASK-3"]})
    assert sent.status_code == 200
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'request_sent'")[0]["n"] == 3
    (mail,) = emails_to(DANA["email"])
    assert "3 requests" in mail["headline"] and mail["detail"] == ""
    assert sorted(r["email_status"] for r in rows("SELECT email_status FROM notifications")) == [
        "not_sent", "not_sent", "sent"]


def test_tagging_a_client_on_a_request_that_is_already_sent_tells_them() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    raise_and_send(engagement, "ASK-1")
    MAILS.clear()
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [ids[DANA["email"]]]}).status_code == 200
    assert portal_kinds(token) == ["request_sent"] and len(emails_to(DANA["email"])) == 1


# --- replies ----------------------------------------------------------------------------------

def test_a_client_reply_tells_the_assignees_and_the_requester_and_not_the_author() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    assert req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(OUTSIDER)}).status_code == 201
    MAILS.clear()
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "Here you go"})
    assert reply.status_code == 201, reply.text
    assert kinds("colleague") == ["request_reply", "request_assigned"]  # the assignee
    assert kinds("a_member") == ["request_reply"]  # the requester (who raised it)
    assert kinds("outsider") == []  # on the engagement, but neither assigned nor the requester
    assert kinds("a_admin") == []  # admins read the activity view instead
    assert "request_reply" not in portal_kinds(dana)  # a client never hears about their own reply
    (note,) = [n for n in req("GET", ORG, "a_member").json()["items"] if n["kind"] == "request_reply"]
    assert note["title"] == "Dana Reyes replied: August gap" and note["engagement_id"] == engagement
    assert {to for _t, to, _v in MAILS} == {"colleague@acme.test", "member@acme.test"}
    assert all("Dana" not in str(v) and "August gap" not in str(v) and "Here you go" not in str(v) for _t, _to, v in MAILS)

    # a burst of replies is one email each, but every reply is in the app
    for number in range(3):
        assert req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana,
                   data={"body": f"more {number}"}).status_code == 201
    assert len(MAILS) == 2
    assert kinds("a_member").count("request_reply") == 4
    # a double submit (the same idempotency key) is not told twice
    key = {"Idempotency-Key": "once-1"}
    for _ in range(2):
        req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "x"}, headers=key)
    assert kinds("a_member").count("request_reply") == 5


def test_a_team_reply_tells_the_tagged_clients_not_the_author() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    MAILS.clear()
    made = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "colleague", data={"body": "Thanks Dana"})
    assert made.status_code == 201, made.text
    assert portal_kinds(dana) == ["request_reply", "request_sent"]
    (mail,) = emails_to(DANA["email"])
    assert mail["detail"] == "" and "August gap" not in str(mail) and "Thanks Dana" not in str(mail)
    assert kinds("colleague") == ["request_assigned"]  # the author hears nothing
    assert kinds("a_member") == []
    # a request nobody tagged tells no client; a draft is not there for a client at all
    raise_and_send(engagement, "ASK-2")
    before = len(MAILS)
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-2/replies", "a_member", data={"body": "note"}).status_code == 201
    assert len(MAILS) == before and rows("SELECT count(*) AS n FROM notifications WHERE ask_id = 'ASK-2'")[0]["n"] == 0


def test_a_withdrawn_request_tells_no_client() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/withdraw", "a_member", body={"reason": "mistake"}).status_code == 200
    before = rows("SELECT count(*) AS n FROM notifications")[0]["n"]
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", data={"body": "ignore"}).status_code == 201
    assert rows("SELECT count(*) AS n FROM notifications")[0]["n"] == before
    assert post_follow_up(engagement).json() == {"detail": "request_not_open"}


# --- follow-up --------------------------------------------------------------------------------

def test_follow_up_adds_a_team_reply_notifies_again_and_is_limited_to_one_an_hour() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    MAILS.clear()
    first = post_follow_up(engagement, body={"message": "Any news on the August gap?"})
    assert first.status_code == 201, first.text
    assert first.json()["notified"] == 1 and first.json()["reply"]["authorKind"] == "team"
    assert first.json()["reply"]["body"] == "Any news on the August gap?"
    assert portal_kinds(dana) == ["request_follow_up", "request_sent"]
    (mail,) = emails_to(DANA["email"])
    assert "following up" in mail["headline"] and mail["detail"] == "" and "August gap" not in str(mail)
    assert "Any news" not in str(mail)

    second = post_follow_up(engagement)  # a double submit, or an impatient second click
    assert (second.status_code, second.json()) == (429, {"detail": "follow_up_too_soon"})
    assert 1 <= int(second.headers["Retry-After"]) <= 3600
    assert len(rows("SELECT 1 FROM request_replies WHERE author_kind = 'team'")) == 1
    other = req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", "colleague", body={})
    assert other.status_code == 429  # the limit is the request's, not the person's

    rows("UPDATE audit_logs SET created_at = now() - interval '61 minutes' WHERE event_type = 'request_follow_up'")
    third = post_follow_up(engagement)  # no message: the default line
    assert third.status_code == 201 and third.json()["reply"]["body"] == "Following up on this request."
    thread = req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member").json()
    assert [r["authorKind"] for r in thread["replies"]] == ["team", "team"]
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'request_follow_up'")[0]["n"] == 2
    assert len(rows("SELECT 1 FROM audit_logs WHERE event_type = 'request_follow_up'")) == 2


def test_follow_up_refusals() -> None:
    seed_people()
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    raise_and_send(engagement, "ASK-1", send=False)
    assert post_follow_up(engagement).json() == {"detail": "request_not_open"}  # a draft
    raise_and_send(engagement, "ASK-2")
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-2/follow-up", "a_member", body={}).json() == {
        "detail": "no_client_contacts"}
    assert req("POST", f"{BASE}/{engagement}/requests/NOPE/follow-up", "a_member", body={}).json() == {
        "detail": "request_not_found"}
    raise_and_send(engagement, "ASK-3")
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-3/people", "a_member",
               body={"client_contacts": [ids[DANA["email"]]]}).status_code == 200
    url = f"{BASE}/{engagement}/requests/ASK-3/follow-up"
    for bad in ({"message": "x" * 10001}, {"message": "bad\u0000nul"}, {"message": 5}, {"other": 1}):
        assert req("POST", url, "a_member", body=bad).status_code == 422, bad
    assert req("POST", url, token, body={}).status_code in (403, 404)  # a client cannot follow up
    assert req("POST", url, "a_member", body={"message": "  é中\U0001f600  "}).status_code == 201
    assert rows("SELECT body FROM request_replies WHERE ask_id = 'ASK-3'")[0]["body"] == "é中\U0001f600"
    assert rows("SELECT count(*) AS n FROM request_replies WHERE ask_id <> 'ASK-3'")[0]["n"] == 0  # refusals wrote nothing


# --- two people at once ------------------------------------------------------------------------

def both(*calls: tuple[str, str, dict[str, Any], str]) -> list[Any]:
    async def together() -> list[Any]:
        return list(await asyncio.gather(*[_send(method, path, token, body=body) for method, path, body, token in calls]))

    return asyncio.run(together())


def people_of(engagement: str) -> dict[str, Any]:
    payload = rows("SELECT payload::text AS p FROM workpaper_items WHERE kind = 'ask' AND item_key = 'ASK-1'")[0]["p"]
    return json.loads(payload)


def test_two_people_adding_at_once_both_stay_on_the_request() -> None:
    engagement, ids, _ = scene(client=False, tag=(), assign=False)
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    dana, sam = ids[DANA["email"]], ids[SAM["email"]]
    for _round in range(3):
        rows("UPDATE workpaper_items SET payload = payload - 'client_contacts' - 'assignees' WHERE item_key = 'ASK-1'")
        first, second = both(
            ("POST", url, {"client_contacts": [dana], "confirmed_contacts": [dana]}, "a_member"),
            ("POST", url, {"client_contacts": [sam], "confirmed_contacts": [sam], "assignees": [str(COLLEAGUE)]},
             "colleague"))
        assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
        held = people_of(engagement)
        assert sorted(held["client_contacts"]) == sorted([dana, sam]) and held["assignees"] == [str(COLLEAGUE)]


def test_someone_who_left_the_engagement_does_not_block_adding_others() -> None:
    engagement, ids, _ = scene(client=False, tag=())
    rows("UPDATE engagement_members SET removed_at = now() WHERE user_id = $1", COLLEAGUE)
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    done = req("POST", url, "a_member", body={"assignees": [str(A_ADMIN)]})
    assert done.status_code == 200, done.text
    assert done.json()["ask"]["assignees"] == [str(COLLEAGUE), str(A_ADMIN)]
    assert req("POST", url, "a_member", body={"assignees": [str(OUTSIDER)]}).json() == {"detail": "not_a_member"}
    assert req("POST", url, "a_member", body={}).json() == {"detail": "nothing_to_change"}


def test_a_contact_is_never_emailed_who_was_not_confirmed() -> None:
    engagement, ids, dana = scene(tag=())
    assert dana is not None
    url = f"{BASE}/{engagement}/requests/ASK-1/people"
    contact = ids[DANA["email"]]
    MAILS.clear()
    # the request was sent after the window was opened: nothing was said about email, so nothing happens
    refused = req("POST", url, "a_member", body={"client_contacts": [contact]})
    assert (refused.status_code, refused.json()) == (409, {"detail": "contacts_changed"})
    assert "client_contacts" not in people_of(engagement) and MAILS == []
    done = req("POST", url, "a_member", body={"client_contacts": [contact], "confirmed_contacts": [contact]})
    assert done.json()["contacts_added"] == 1 and done.json()["contacts_emailed"] == 1
    assert len(emails_to(DANA["email"])) == 1


def test_a_follow_up_is_refused_when_the_contacts_are_not_those_confirmed() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    contact, sam = ids[DANA["email"]], ids[SAM["email"]]
    MAILS.clear()
    added = req("POST", f"{BASE}/{engagement}/requests/ASK-1/people", "colleague",
                body={"client_contacts": [sam], "confirmed_contacts": [sam]})
    assert added.status_code == 200 and added.json()["contacts_emailed"] == 0  # Sam has no portal access
    refused = post_follow_up(engagement, body={"client_contacts": [contact]})
    assert (refused.status_code, refused.json()) == (409, {"detail": "contacts_changed"})
    assert MAILS == [] and rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    assert post_follow_up(engagement, body={"client_contacts": [sam, contact]}).status_code == 201


def test_two_follow_ups_at_once_email_once() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    MAILS.clear()
    url = f"{BASE}/{engagement}/requests/ASK-1/follow-up"
    body = {"client_contacts": [ids[DANA["email"]]]}
    answers = both(("POST", url, body, "a_member"), ("POST", url, body, "colleague"))
    assert sorted(a.status_code for a in answers) == [201, 429]
    assert len(emails_to(DANA["email"])) == 1


def test_a_follow_up_that_emails_nobody_does_not_use_up_the_hour() -> None:
    engagement, ids, _ = scene(client=False)
    MAILS.clear()
    for _round in range(2):
        sent = post_follow_up(engagement)
        assert sent.status_code == 201 and sent.json()["notified"] == 0, sent.text
    assert MAILS == []


# --- email failure ----------------------------------------------------------------------------

def test_an_email_failure_is_recorded_and_never_fails_the_action() -> None:
    engagement, ids, dana = scene(send=False)
    assert dana is not None
    MAIL_FAILS["on"] = True
    sent = req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ["ASK-1"]})
    assert sent.status_code == 200, sent.text
    assert portal_kinds(dana) == ["request_sent"]  # in-app works without email
    assert rows("SELECT email_status FROM notifications WHERE kind = 'request_sent'")[0]["email_status"] == "failed"
    assert post_follow_up(engagement).status_code == 201
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "ok"})
    assert reply.status_code == 201
    assert kinds("colleague").count("request_reply") == 1
    assert {r["email_status"] for r in rows("SELECT email_status FROM notifications WHERE kind <> 'request_assigned'")
            } == {"failed"}  # (the assignment was told before the mail broke)
    # the admin view shows the failure
    items = req("GET", f"{BASE}/{engagement}/requests/activity", "a_admin").json()["items"]
    assert items and {i["emailStatus"] for i in items if i["kind"] != "request_assigned"} == {"failed"}


def test_an_email_that_raises_is_also_only_recorded() -> None:
    from backend.app.core import db as core_db
    from backend.app.services import request_notification_service as notifications
    from backend.app.services.task_service import PendingEmail

    seed_people()
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    nid = rows("INSERT INTO notifications (org_id, user_id, kind, title, email_status) SELECT $1, id, 'request_sent', "
               "'t', 'pending' FROM users WHERE role = 'client' RETURNING id", ORG_A)[0]["id"]

    def boom(template: str, to: str, variables: dict[str, Any]) -> bool:
        raise RuntimeError("mailbox rejected")

    async def run() -> None:
        engine = core_db.create_engine(APP_URL or "", pool_size=1, max_overflow=0)
        try:
            background = SimpleNamespace(add_task=lambda fn, *a: asyncio.get_event_loop().create_task(fn(*a)))
            notifications.schedule_emails(background, core_db.build_sessionmaker(engine), boom, ORG_A,
                                          [PendingEmail(nid, "dana@client.test", "request_notice", {})])
            await asyncio.sleep(0.5)
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert rows("SELECT email_status FROM notifications WHERE id = $1", nid)[0]["email_status"] == "failed"


# --- the engagement's view --------------------------------------------------------------------

def test_the_activity_view_lists_every_request_notification_for_the_team() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "hi"})
    post_follow_up(engagement)
    for token in ("a_admin", "a_member", "colleague"):
        response = req("GET", f"{BASE}/{engagement}/requests/activity", token)
        assert response.status_code == 200, (token, response.text)
        body = response.json()
        assert body["total"] == 5, token  # assigned, sent, two replies (Casey and the requester), follow-up
        assert {i["kind"] for i in body["items"]} == {"request_assigned", "request_sent", "request_reply",
                                                      "request_follow_up"}
        assert {i["recipientKind"] for i in body["items"]} == {"team", "client"}
        assert set(body["items"][0]) == {"id", "kind", "askId", "title", "recipientUserId", "recipientName",
                                         "recipientKind", "emailStatus", "readAt", "createdAt"}
    filtered = req("GET", f"{BASE}/{engagement}/requests/activity?kind=request_follow_up", "a_admin").json()
    assert [i["recipientName"] for i in filtered["items"]] == ["Dana Reyes"] and filtered["total"] == 1
    assert req("GET", f"{BASE}/{engagement}/requests/activity?ask_id=OTHER", "a_admin").json() == {"items": [], "total": 0}
    paged = req("GET", f"{BASE}/{engagement}/requests/activity?limit=2&offset=1", "a_admin").json()
    assert len(paged["items"]) == 2 and paged["total"] == 5
    for query in ("kind=bogus", "limit=0", "limit=201", "offset=-1", "limit=abc"):
        assert req("GET", f"{BASE}/{engagement}/requests/activity?{query}", "a_admin").status_code == 422, query
    # a member who is not on the engagement, a client, another org and a deleted/unknown engagement
    seed_ok = req("GET", f"{BASE}/{engagement}/requests/activity", "outsider")
    assert seed_ok.status_code == 404
    assert req("GET", f"{BASE}/{engagement}/requests/activity", dana).status_code in (403, 404)
    assert req("GET", f"{BASE}/{engagement}/requests/activity", "b_member").status_code == 404
    assert req("GET", f"{BASE}/{uuid.uuid4()}/requests/activity", "a_admin").status_code == 404
    assert req("GET", f"{BASE}/{engagement}/requests/activity", None).status_code == 401


def test_another_orgs_engagement_never_shows_in_the_activity_view() -> None:
    engagement, ids, dana = scene()
    other = create("b_member")["id"]
    raise_and_send(other, "ASK-1", token="b_member")
    assert req("GET", f"{BASE}/{other}/requests/activity", "b_member").json() == {"items": [], "total": 0}
    assert req("GET", f"{BASE}/{other}/requests/activity", "a_admin").status_code == 404
    assert rows("SELECT count(*) AS n FROM notifications WHERE engagement_id = $1", uuid.UUID(other))[0]["n"] == 0


# --- the client's own notifications -----------------------------------------------------------

def test_the_client_reads_marks_and_clears_their_own_notifications() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    post_follow_up(engagement)
    listed = req("GET", f"{PORTAL}/notifications", dana).json()
    assert listed["unreadCount"] == 2 and [n["kind"] for n in listed["items"]] == ["request_follow_up", "request_sent"]
    first = listed["items"][0]
    assert set(first) == {"id", "kind", "title", "link", "engagementId", "askId", "readAt", "createdAt"}
    assert first["engagementId"] == engagement and first["askId"] == "ASK-1" and first["readAt"] is None
    assert first["link"] == f"/portal?e={engagement}&ask=ASK-1" and first["title"] == "Follow-up: August gap"
    read = req("POST", f"{PORTAL}/notifications/{first['id']}/read", dana)
    assert read.status_code == 200 and read.json()["readAt"] is not None
    assert req("POST", f"{PORTAL}/notifications/{first['id']}/read", dana).status_code == 200  # again: no change
    assert req("GET", f"{PORTAL}/notifications?unread_only=true", dana).json()["unreadCount"] == 1
    assert [n["kind"] for n in req("GET", f"{PORTAL}/notifications?unread_only=true", dana).json()["items"]] == [
        "request_sent"]
    assert req("POST", f"{PORTAL}/notifications/read-all", dana).json() == {"updated": 1}
    assert req("POST", f"{PORTAL}/notifications/read-all", dana).json() == {"updated": 0}
    for bad in ("not-a-uuid", str(uuid.uuid4()), "x" * 3000):
        response = req("POST", f"{PORTAL}/notifications/{bad}/read", dana)
        assert response.status_code == 404, bad
    for query in ("limit=0", "limit=101", "offset=-1"):
        assert req("GET", f"{PORTAL}/notifications?{query}", dana).status_code == 422, query
    # the team's routes do not exist for a client, and the portal's do not for the team
    assert req("GET", ORG, dana).status_code in (403, 404)
    assert req("GET", f"{PORTAL}/notifications", "a_member").status_code == 404
    assert req("GET", f"{PORTAL}/notifications", None).status_code == 401
    assert len(req("GET", ORG, "a_member").json()["items"]) == 0  # and the team's own bell has none of Dana's


def test_a_client_cannot_read_another_clients_notification_and_loses_them_with_access() -> None:
    engagement, ids, dana = scene(tag=("dana", "sam"))
    assert dana is not None
    sam = invited_client(engagement, ids[SAM["email"]], SAM["email"])
    post_follow_up(engagement)
    dana_note = req("GET", f"{PORTAL}/notifications", dana).json()["items"][0]
    assert req("POST", f"{PORTAL}/notifications/{dana_note['id']}/read", sam).status_code == 404
    assert rows("SELECT read_at FROM notifications WHERE id = $1", uuid.UUID(dana_note["id"]))[0]["read_at"] is None
    assert len(req("GET", f"{PORTAL}/notifications", sam).json()["items"]) == 1  # Sam: the follow-up only
    # Dana keeps another engagement; revoked from this one, she sees none of its notifications
    other, other_ids = engagement_with_contacts(contacts=[DANA], name="FY2025")
    assert req("POST", invite_url(other, other_ids[DANA["email"]])).status_code == 201
    assert req("DELETE", invite_url(engagement, ids[DANA["email"]], "access")).status_code == 204
    token = session_for(DANA["email"], "dana-2")
    assert req("GET", f"{PORTAL}/notifications", token).json() == {"items": [], "unreadCount": 0}
    assert req("POST", f"{PORTAL}/notifications/{dana_note['id']}/read", token).status_code == 404


# --- what a client does, for the team ---------------------------------------------------------

def test_a_client_upload_tells_the_engagement_team_once_per_burst() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    MAILS.clear()
    for name in ("a.pdf", "b.pdf"):
        up = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", dana, files=[pdf_file(name)])
        assert up.status_code == 201, up.text
    for who in ("a_member", "colleague"):
        assert kinds(who).count("client_upload") == 2
    assert kinds("a_admin") == [] and kinds("outsider") == []  # not on the engagement
    assert len([m for m in MAILS if m[1] == "member@acme.test"]) == 1  # one email for the burst
    title = req("GET", ORG, "a_member").json()["items"][0]["title"]
    assert title == "Dana Reyes uploaded files for FY2024 GHG verification"
    assert all("a.pdf" not in str(v) and "Dana" not in str(v) for _t, _to, v in MAILS)


def test_the_client_done_hook_tells_the_team_with_the_agreed_text() -> None:
    engagement, ids, dana = scene()
    row = rows("SELECT id, org_id, name FROM engagements WHERE id = $1", uuid.UUID(engagement))[0]
    client = rows("SELECT id FROM users WHERE role = 'client'")[0]["id"]
    user = SimpleNamespace(id=client, email=DANA["email"], full_name=None, first_name="Dana", last_name="Reyes")

    async def call_hook(kind: str) -> list[Any]:
        engine = db.create_engine(APP_URL or "", pool_size=1, max_overflow=0)
        try:
            sessionmaker = db.build_sessionmaker(engine)
            async with sessionmaker() as session, session.begin():
                await db.set_tenant(session, ORG_A)
                return await portal.on_client_activity(session, dict(row), user, kind=kind)  # type: ignore[arg-type]
        finally:
            await engine.dispose()

    emails = asyncio.run(call_hook("client_done"))
    sentence = "Dana Reyes has finished uploading for FY2024 GHG verification"
    generic = "A client has finished uploading in Sustentra."  # emails never name the client or the engagement
    assert [e.variables["headline"] for e in emails] == [generic] * 2  # a_member and Casey
    assert all("Dana" not in str(e.variables) and "GHG" not in str(e.variables) for e in emails)
    assert sorted(e.to for e in emails) == ["colleague@acme.test", "member@acme.test"]
    notes = rows("SELECT title, kind, user_id FROM notifications WHERE kind = 'client_done'")
    assert [n["title"] for n in notes] == [sentence] * 2
    # an unknown kind tells nobody and does not raise
    assert asyncio.run(call_hook("something_new")) == []
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'client_done'")[0]["n"] == 2


def test_the_client_done_hook_falls_back_to_admins_when_the_engagement_has_no_team() -> None:
    seed_people()
    eid = rows("INSERT INTO engagements (org_id, name) VALUES ($1, 'No team') RETURNING id", ORG_A)[0]["id"]
    user = SimpleNamespace(id=uuid.uuid4(), email="c@client.test", full_name="Pat Client", first_name=None, last_name=None)

    async def call_hook() -> list[Any]:
        engine = db.create_engine(APP_URL or "", pool_size=1, max_overflow=0)
        try:
            async with db.build_sessionmaker(engine)() as session, session.begin():
                await db.set_tenant(session, ORG_A)
                return await portal.on_client_activity(
                    session, {"id": eid, "org_id": ORG_A, "name": "No team"}, user, kind="client_done")  # type: ignore[arg-type]
        finally:
            await engine.dispose()

    assert [e.to for e in asyncio.run(call_hook())] == ["admin@acme.test"]


# --- the existing task bell is unchanged ------------------------------------------------------

def test_request_notifications_show_in_the_team_bell_with_their_engagement_and_request() -> None:
    engagement, ids, dana = scene()
    bell = req("GET", ORG, "colleague").json()
    assert bell["unread_count"] == 1
    (note,) = bell["items"]
    assert (note["kind"], note["task_id"], note["engagement_id"], note["ask_id"]) == (
        "request_assigned", None, engagement, "ASK-1")
    assert note["link"].startswith("/?view=evidence&e=" + engagement) and note["email_status"] == "sent"
    assert req("POST", f"{ORG}/{note['id']}/read", "colleague").json()["read_at"] is not None
    assert req("GET", f"{ORG}/unread-count", "colleague").json() == {"unread_count": 0}


def test_the_done_button_tells_the_team_once_and_the_email_is_sent_after_the_commit() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    MAILS.clear()
    first = req("POST", f"{PORTAL}/engagements/{engagement}/done", dana, body={})
    assert first.status_code == 200, first.text
    sentence = "Dana Reyes has finished uploading for FY2024 GHG verification"
    assert kinds("a_member").count("client_done") == 1 and kinds("colleague").count("client_done") == 1
    done_mails = [(to, v) for _t, to, v in MAILS if "finished uploading" in v.get("headline", "")]
    assert {to for to, _v in done_mails} == {"member@acme.test", "colleague@acme.test"}
    assert all("Dana" not in str(v) and "GHG" not in str(v) and "Acme" not in str(v) for _to, v in done_mails)
    done_note = [n for n in req("GET", ORG, "a_member").json()["items"] if n["kind"] == "client_done"][0]
    assert done_note["title"] == sentence  # the named sentence is in-app only
    assert req("POST", f"{PORTAL}/engagements/{engagement}/done", dana, body={}).status_code == 200  # a double click
    assert kinds("a_member").count("client_done") == 1


def test_someone_removed_from_the_engagement_is_no_longer_told() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    # Casey (assigned) is removed from the engagement: BE-9 membership ends
    assert req("DELETE", f"{BASE}/{engagement}/members/{COLLEAGUE}", "a_member").status_code == 204
    MAILS.clear()
    before = kinds("colleague")
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "x"})
    assert reply.status_code == 201
    assert kinds("colleague") == before and not [m for m in MAILS if m[1] == "colleague@acme.test"]
    assert "request_reply" in kinds("a_member")  # the requester is still on it
    up = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", dana, files=[pdf_file("z.pdf")])
    assert up.status_code == 201 and kinds("colleague") == before
    # an admin is never "removed": assigning an admin still tells them
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"assignees": [str(A_ADMIN)]}).status_code == 200
    assert kinds("a_admin") == ["request_assigned"]


def test_a_failed_notification_write_never_fails_the_action(monkeypatch: Any) -> None:
    from backend.app.services import request_notification_service as notifications

    engagement, ids, dana = scene()
    assert dana is not None
    # a database error on the notification insert itself (a NULL title): rolled back to a savepoint, logged, skipped
    monkeypatch.setattr(notifications, "_clip", lambda value, limit: None)
    done = req("POST", f"{PORTAL}/engagements/{engagement}/done", dana, body={})
    assert done.status_code == 200, done.text
    up = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", dana, files=[pdf_file("w.pdf")])
    assert up.status_code == 201, up.text
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana, data={"body": "still here"})
    assert reply.status_code == 201
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind IN ('client_done', 'client_upload')")[0]["n"] == 0
    assert rows("SELECT count(*) AS n FROM client_done_events")[0]["n"] == 1  # the Done itself stands
    assert rows("SELECT count(*) AS n FROM request_replies WHERE author_kind = 'client'")[0]["n"] == 1
    monkeypatch.undo()

    # a failure while finding the recipients is also contained
    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(notifications, "engagement_team", boom)
    up2 = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", dana, files=[pdf_file("v.pdf")])
    assert up2.status_code == 201, up2.text


def test_reopening_a_resolved_request_tells_the_tagged_client_and_the_assignee_but_not_the_actor() -> None:
    engagement, ids, dana = scene()
    assert dana is not None
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member", body={}).status_code == 200
    MAILS.clear()
    rows("DELETE FROM notifications")
    reopened = req("POST", f"{BASE}/{engagement}/requests/ASK-1/reopen", "a_member")
    assert reopened.status_code == 200, reopened.text
    assert portal_kinds(dana) == ["request_reopened"]
    assert kinds("colleague") == ["request_reopened"]
    assert "request_reopened" not in kinds("a_member")  # the person who reopened it
    (mail,) = emails_to(DANA["email"])
    assert mail["headline"] == "Your audit team has reopened a request." and mail["detail"] == ""
    assert "Please send" not in str(mail) and len(emails_to("colleague@acme.test")) == 1
    assert req("GET", f"{BASE}/{engagement}/requests/activity?kind=request_reopened", "a_member").json()["total"] == 2


def test_reopening_a_request_with_nobody_tagged_writes_no_notification() -> None:
    engagement, _, _ = scene(client=False, tag=(), assign=False)
    req("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member", body={})
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/reopen", "a_member").status_code == 200
    assert rows("SELECT count(*) AS n FROM notifications WHERE kind = 'request_reopened'")[0]["n"] == 0
