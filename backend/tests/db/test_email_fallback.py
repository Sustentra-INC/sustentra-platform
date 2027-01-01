# ruff: noqa: F811
"""Email as the fallback for a contact without portal access: Reply-To on the first send, replies and follow-ups by
email, and an answer that came by email recorded by a team member. Real Postgres + RLS; the sender is replaced.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.core.config import get_settings
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    BASE,
    DANA,
    MAILS,
    PORTAL,
    SAM,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)
from backend.tests.db.test_request_replies import pdf_file, uploads  # noqa: F401 - `uploads` is an autouse fixture
from backend.tests.db.test_request_send_message import draft, limit, send

SENDER = "member@acme.test"


@pytest.fixture(autouse=True)
def fallback_on(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("REQUEST_EMAIL_FALLBACK_ENABLED", "true")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUEST_EMAIL_FALLBACK_ENABLED", "false")
    get_settings.cache_clear()


def sent_to_both() -> tuple[str, dict[str, str], str]:
    """A request sent to Dana (who has portal access) and Sam (who has none)."""

    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    draft(engagement, "ASK-1")
    out = send(engagement, ["ASK-1"], subject="August bill", body="Please send it.",
               recipients=[{"contactId": ids[DANA["email"]]}, {"contactId": ids[SAM["email"]]}])
    assert out.status_code == 200, out.text
    return engagement, ids, token


def reply(engagement: str, token: str | None = "a_member", **data: str) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", token, data=data, multipart=True)


def to(address: str) -> list[dict[str, Any]]:
    return [v for _, a, v in MAILS if a == address]


def statuses(answer: dict[str, Any], ids: dict[str, str]) -> dict[str, str]:
    names = {v: k for k, v in ids.items()}
    return {names[r["contactId"]]: r["status"] for r in answer["emails"]}


def audits(event: str) -> list[str]:
    return [r["m"] for r in rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type = $1", event)]


def test_the_first_send_carries_reply_to_only_for_the_contact_without_access() -> None:
    sent_to_both()
    assert to(SAM["email"])[0]["reply_to"] == SENDER and to(SAM["email"])[0]["link"] == ""
    assert "not read" not in to(SAM["email"])[0]["footer"]
    assert "reply_to" not in to(DANA["email"])[0] and "not read" in to(DANA["email"])[0]["footer"]


def test_off_nothing_changes() -> None:
    mp = pytest.MonkeyPatch()
    off(mp)
    try:
        engagement, ids, _ = sent_to_both()
        assert all("reply_to" not in v for _, _, v in MAILS)
        MAILS.clear()
        made = reply(engagement, body="Any news?")
        assert made.status_code == 201 and "emails" not in made.json()
        assert to(SAM["email"]) == []
        chased = req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", body={})
        assert chased.status_code == 201 and set(chased.json()) == {"reply", "notified"} and to(SAM["email"]) == []
        refused = reply(engagement, body="x", receivedByEmailFrom=ids[SAM["email"]])
        assert refused.status_code == 409 and refused.json() == {"detail": "email_fallback_off"}
        assert rows("SELECT count(*) AS n FROM request_replies WHERE author_kind = 'client'")[0]["n"] == 0
    finally:
        mp.undo()


def test_a_reply_and_a_follow_up_reach_the_contact_without_access_by_email() -> None:
    engagement, ids, token = sent_to_both()
    MAILS.clear()
    made = reply(engagement, body="Which month is missing?")
    assert made.status_code == 201, made.text
    assert statuses(made.json(), ids) == {DANA["email"]: "portal", SAM["email"]: "queued"}
    (mail,) = to(SAM["email"])
    assert mail["message"] == "Which month is missing?" and mail["reply_to"] == SENDER and mail["link"] == ""
    assert [t for t, a, _ in MAILS if a == DANA["email"]] == ["request_notice"]  # today's notice, no reply text
    assert "Which month" not in str(to(DANA["email"]))

    MAILS.clear()
    chased = req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", body={"message": "Any news?"})
    assert chased.status_code == 201, chased.text
    assert statuses(chased.json(), ids) == {DANA["email"]: "portal", SAM["email"]: "queued"}
    assert to(SAM["email"])[0]["message"] == "Any news?" and to(SAM["email"])[0]["reply_to"] == SENDER
    assert len(audits("request_message_sent")) == 4  # two on the send, one each here
    assert "Any news" not in str(audits("request_message_sent") + audits("request_reply_added"))
    # the portal's thread has no trace of how anyone was emailed
    shown = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token).text
    assert SAM["email"] not in shown and "recordedByUserId" not in shown


def test_a_double_submit_emails_once() -> None:
    engagement, _ids, _ = sent_to_both()
    MAILS.clear()
    for expected in (201, 200):
        made = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", data={"body": "Once"}, multipart=True,
                   headers={"Idempotency-Key": "k-1"})
        assert made.status_code == expected
    assert len(to(SAM["email"])) == 1


def test_a_files_only_reply_names_no_file_and_sends_no_email() -> None:
    engagement, ids, _ = sent_to_both()
    MAILS.clear()
    made = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", files=[pdf_file("payroll.pdf")])
    assert made.status_code == 201, made.text
    assert statuses(made.json(), ids)[SAM["email"]] == "no_text"
    assert to(SAM["email"]) == [] and "payroll" not in str(MAILS)


def test_a_contact_whose_access_was_removed_gets_no_reply_text() -> None:
    engagement, ids, _ = sent_to_both()
    assert req("DELETE", f"{BASE}/{engagement}/client-contacts/{ids[DANA['email']]}/access").status_code == 204
    MAILS.clear()
    made = reply(engagement, body="Hello")
    assert statuses(made.json(), ids) == {DANA["email"]: "access_removed", SAM["email"]: "queued"}
    assert to(DANA["email"]) == []


def test_replies_count_against_the_hourly_limit_and_are_refused_before_saving(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, _ids, _ = sent_to_both()  # two typed emails used
    limit(monkeypatch, request_message_user_per_hour=3, request_email_fallback_enabled=True)
    MAILS.clear()
    assert reply(engagement, body="one").status_code == 201  # third
    over = reply(engagement, body="two")
    assert over.status_code == 429 and over.json() == {"detail": "too_many_emails"}, over.text
    assert int(over.headers["retry-after"]) >= 60 and len(to(SAM["email"])) == 1
    chased = req("POST", f"{BASE}/{engagement}/requests/ASK-1/follow-up", body={})
    assert chased.status_code == 429
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 1


def test_an_emailed_answer_is_recorded_by_the_team_member_and_moves_the_request_on() -> None:
    engagement, ids, token = sent_to_both()
    MAILS.clear()
    made = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies",
               data={"body": "Here it is.", "receivedByEmailFrom": ids[SAM["email"]]}, files=[pdf_file()])
    assert made.status_code == 201, made.text
    answer = made.json()
    member = rows("SELECT id FROM users WHERE email = $1", SENDER)[0]["id"]
    assert (answer["authorKind"], answer["via"], answer["recordedByUserId"]) == ("client", "email", str(member))
    assert answer["authorName"].startswith("Sam Ortiz (by email, recorded by ")
    assert "emails" not in answer and MAILS == []  # recording sends nothing
    stored = rows("SELECT via, recorded_by, author_user_id FROM request_replies")[0]
    assert (stored["via"], stored["recorded_by"], stored["author_user_id"]) == ("email", member, member)
    thread = req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread").json()
    assert thread["ask"]["status"] == "awaiting_review" and thread["replies"][0]["via"] == "email"
    shown = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token).json()["replies"][0]
    assert shown["authorName"] == answer["authorName"] and shown["mine"] is False
    assert "recordedByUserId" not in shown
    assert audits("client_reply_added") == []  # never logged as the client's own act
    (logged,) = audits("request_reply_added")
    assert '"recorded_by_team": true' in logged and "Here it is" not in logged
    actor = rows("SELECT actor_user_id FROM audit_logs WHERE event_type = 'request_reply_added'")[0]
    assert actor["actor_user_id"] == member


def test_who_cannot_record_and_what_is_refused() -> None:
    engagement, ids, token = sent_to_both()
    data = {"body": "x", "receivedByEmailFrom": ids[SAM["email"]]}
    path = f"{BASE}/{engagement}/requests/ASK-1/replies"
    assert req("POST", path, None, data=data, multipart=True).status_code == 401
    assert req("POST", path, token, data=data, multipart=True).status_code in (403, 404)  # a client, team route
    assert req("POST", path, "b_member", data=data, multipart=True).status_code == 404  # another organisation
    assert req("POST", path, "provider", data=data, multipart=True).status_code == 403
    unknown = reply(engagement, body="x", receivedByEmailFrom="nobody")
    assert unknown.status_code == 422 and unknown.json() == {"detail": "unknown_contact"}
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    # the portal takes no such field: the client's message is the client's
    own = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data=data, multipart=True)
    assert own.status_code == 201, own.text
    stored = rows("SELECT via, recorded_by FROM request_replies")[0]
    assert (stored["via"], stored["recorded_by"]) == ("portal", None)


def test_a_key_already_used_by_another_kind_of_reply_is_refused_and_nothing_is_lost() -> None:
    engagement, ids, _ = sent_to_both()
    url = f"{BASE}/{engagement}/requests/ASK-1/replies"
    key = {"Idempotency-Key": "same-key"}

    def post(**data: str) -> Any:
        return req("POST", url, "a_member", data=data, multipart=True, headers=key)

    assert post(body="Team words").status_code == 201
    refused = post(body="Client words", receivedByEmailFrom=ids[SAM["email"]])
    assert (refused.status_code, refused.json()) == (409, {"detail": "idempotency_key_reused"})
    assert post(body="Team words").status_code == 200  # the same submit again is still the same reply
