# ruff: noqa: F811
"""Sending a request needs someone to reach: 409 ``request_has_no_recipient`` when a request being sent has no
tagged client contact with portal access and no assignee who can still see the engagement. Real Postgres + RLS.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    BASE,
    DANA,
    ORG_A,
    SAM,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pytestmark,
    req,
    rows,
    seeded,
)

REAL_RECIPIENT_CHECK = True  # the conftest stubs the rule for every other module

CASEY = uuid.UUID("aaaaaaaa-3333-0000-0000-0000000000f1")  # an org A member
SOURCE = {"origin": "requests_tab", "itemLabel": "August gap"}


def raise_draft(engagement: str, ask_id: str, **people: Any) -> None:
    made = req("POST", f"{BASE}/{engagement}/requests", "a_member",
               body={"id": ask_id, "type": "clarify", "whatIsNeeded": "Please explain the August gap",
                     "source": SOURCE, **people})
    assert made.status_code == 201, made.text


def send(engagement: str, *ask_ids: str) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": list(ask_ids)})


def state_of(engagement: str, ask_id: str) -> str:
    return rows("SELECT payload->>'state' AS s FROM workpaper_items WHERE kind = 'ask' AND item_key = $1", ask_id)[0]["s"]


def sent_events() -> int:
    return len(rows("SELECT 1 FROM audit_logs WHERE event_type = 'request_sent'"))


def test_a_request_with_nobody_to_reach_is_refused_and_nothing_changes() -> None:
    engagement, _ = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    refused = send(engagement, "ASK-1")
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "request_has_no_recipient" and detail["ask_ids"] == ["ASK-1"]
    assert "Nothing was sent" in detail["message"] and "portal access" in detail["message"]
    assert "Claude" not in detail["message"]
    assert state_of(engagement, "ASK-1") == "not_yet_sent" and sent_events() == 0


def test_a_contact_without_portal_access_is_nobody() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])  # never invited
    refused = send(engagement, "ASK-1")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "request_has_no_recipient"
    assert state_of(engagement, "ASK-1") == "not_yet_sent"


def test_a_contact_with_portal_access_is_someone() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    sent = send(engagement, "ASK-1")
    assert sent.status_code == 200, sent.text
    assert state_of(engagement, "ASK-1") == "requested" and sent_events() == 1


def test_an_assignee_who_can_see_the_engagement_is_someone() -> None:
    engagement, _ = engagement_with_contacts()
    rows("INSERT INTO users (id, org_id, email, role, first_name, last_name) "
         "VALUES ($1, $2, 'casey@acme.test', 'org_member', 'Casey', 'Lee')", CASEY, ORG_A)
    added = req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(CASEY)})
    assert added.status_code == 201, added.text
    raise_draft(engagement, "ASK-1", assignees=[str(CASEY)])
    assert send(engagement, "ASK-1").status_code == 200


def test_one_request_with_nobody_stops_the_whole_send() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    raise_draft(engagement, "ASK-2", client_contacts=[ids[SAM["email"]]])  # Sam was never invited
    refused = send(engagement, "ASK-1", "ASK-2")
    assert refused.status_code == 409 and refused.json()["detail"]["ask_ids"] == ["ASK-2"]
    assert state_of(engagement, "ASK-1") == "not_yet_sent" and state_of(engagement, "ASK-2") == "not_yet_sent"
    assert sent_events() == 0


def test_an_already_sent_request_keeps_the_state_rules_refusal() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    assert send(engagement, "ASK-1").status_code == 200
    again = send(engagement, "ASK-1")
    assert again.status_code == 409 and isinstance(again.json()["detail"], str) and "already sent" in again.json()["detail"]
