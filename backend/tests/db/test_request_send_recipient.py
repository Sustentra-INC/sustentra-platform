# ruff: noqa: F811
"""Sending a request with nobody to reach still succeeds, and says so: ``unreached_ask_ids`` and ``warning`` on the
response when a request has no tagged client contact with portal access and no assignee who can still see the
engagement. Real Postgres + RLS.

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


def test_a_request_with_nobody_to_reach_is_sent_with_a_warning() -> None:
    engagement, _ = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    sent = send(engagement, "ASK-1")
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["unreached_ask_ids"] == ["ASK-1"]
    assert body["warning"] == "1 request has nobody to notify: no client contact with portal access and no assignee"
    assert state_of(engagement, "ASK-1") == "requested" and sent_events() == 1  # activity and audit as before


def test_a_contact_without_portal_access_is_nobody() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])  # never invited
    body = send(engagement, "ASK-1").json()
    assert body["unreached_ask_ids"] == ["ASK-1"] and "nobody to notify" in body["warning"]


def test_a_contact_with_portal_access_is_someone() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    sent = send(engagement, "ASK-1")
    assert sent.status_code == 200, sent.text
    assert sent.json()["unreached_ask_ids"] == [] and sent.json()["warning"] is None
    assert state_of(engagement, "ASK-1") == "requested" and sent_events() == 1


def test_an_assignee_who_can_see_the_engagement_is_someone() -> None:
    engagement, _ = engagement_with_contacts()
    rows("INSERT INTO users (id, org_id, email, role, first_name, last_name) "
         "VALUES ($1, $2, 'casey@acme.test', 'org_member', 'Casey', 'Lee')", CASEY, ORG_A)
    added = req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": str(CASEY)})
    assert added.status_code == 201, added.text
    raise_draft(engagement, "ASK-1", assignees=[str(CASEY)])
    done = send(engagement, "ASK-1")
    assert done.status_code == 200 and done.json()["unreached_ask_ids"] == [] and done.json()["warning"] is None


def test_only_the_requests_with_nobody_are_named_and_all_are_sent() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    raise_draft(engagement, "ASK-2", client_contacts=[ids[SAM["email"]]])  # Sam was never invited
    raise_draft(engagement, "ASK-3")
    sent = send(engagement, "ASK-1", "ASK-2", "ASK-3")
    assert sent.status_code == 200, sent.text
    assert sent.json()["unreached_ask_ids"] == ["ASK-2", "ASK-3"]
    assert sent.json()["warning"].startswith("2 requests have nobody to notify")
    assert [state_of(engagement, k) for k in ("ASK-1", "ASK-2", "ASK-3")] == ["requested"] * 3


def test_an_already_sent_request_is_still_refused_by_the_state_rules() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    invited_client(engagement, ids[DANA["email"]])
    assert send(engagement, "ASK-1").status_code == 200
    again = send(engagement, "ASK-1")
    assert again.status_code == 409 and isinstance(again.json()["detail"], str) and "already sent" in again.json()["detail"]
