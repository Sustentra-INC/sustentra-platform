# ruff: noqa: F811
"""The Requests page's server half through the real app and Postgres RLS: the flat list, the reminder, closing with a
conclusion, who may do which, and that the client's answers hold none of it.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from backend.app.core import db
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.db.test_client_portal import (  # noqa: F401 - `clear_mail` and `seeded` are autouse fixtures
    APP_URL,
    BASE,
    DANA,
    MAILS,
    ORIGIN,
    PORTAL,
    _app,
    all_asks,
    audit_count,
    clear_mail,
    engagement_with_contacts,
    httpx,
    invited_client,
    portal_requests,
    pytestmark,
    req,
    rows,
    seeded,
)

CONCLUSION = {"outcome": "misstatement", "corrected": False, "material": True, "reason": "SECRET-REASON invoice short"}


def raise_draft(engagement: str, ask_id: str, **extra: Any) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests", "a_member",
               body={"id": ask_id, "type": "clarify", "whatIsNeeded": "Please explain the August gap",
                     "source": {"origin": "requests_tab", "itemLabel": "August gap", "period": "Aug 2025"}, **extra})


def send(engagement: str, ask_id: str, **extra: Any) -> Any:
    return req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": [ask_id], **extra})


def listed(engagement: str, token: str = "a_member") -> dict[str, Any]:
    got = req("GET", f"{BASE}/{engagement}/requests/list", token)
    assert got.status_code == 200, got.text
    return got.json()


def one(engagement: str, ask_id: str) -> dict[str, Any]:
    return next(i for i in listed(engagement)["items"] if i["id"] == ask_id)


def url(engagement: str, ask_id: str, action: str) -> str:
    return f"{BASE}/{engagement}/requests/{ask_id}/{action}"


def age(ask_id: str, days: int) -> None:
    """Move the send and the reminder ``days`` back."""

    stamp = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    rows("UPDATE workpaper_items SET payload = jsonb_set(jsonb_set(payload, '{reminder,setAt}', to_jsonb($2::text)), "
         "'{history}', (SELECT jsonb_agg(e || jsonb_build_object('at', $2::text)) "
         "FROM jsonb_array_elements(payload->'history') e)) WHERE kind = 'ask' AND item_key = $1", ask_id, stamp)


def test_draft_sent_pending_closed_through_the_list() -> None:
    engagement, _ids = engagement_with_contacts()
    assert raise_draft(engagement, "ASK-1").status_code == 201
    found = one(engagement, "ASK-1")
    assert (found["status"], found["tab"], found["from"], found["period"]) == ("draft", "review", "requests", "Aug 2025")
    assert req("PUT", url(engagement, "ASK-1", "reminder"), "a_member", body={"days": 3}).status_code == 409
    early = req("POST", url(engagement, "ASK-1", "conclude"), "a_member", body=CONCLUSION)
    assert early.status_code == 409 and "hasn't been sent yet" in early.json()["detail"]

    assert send(engagement, "ASK-1").status_code == 200
    found = one(engagement, "ASK-1")
    assert (found["status"], found["tab"], found["reminderDays"], found["followUpDue"]) == ("sent", "awaiting", 3, False)
    assert found["followUpOn"] == (datetime.now(UTC).date() + timedelta(days=3)).isoformat()

    mails = len(MAILS)
    age("ASK-1", 3)
    found = one(engagement, "ASK-1")
    assert (found["status"], found["tab"], found["followUpDue"]) == ("pending", "review", True)
    assert len(MAILS) == mails  # reading a due request sends nothing

    off = req("PUT", url(engagement, "ASK-1", "reminder"), "a_member", body={"days": None})
    assert off.status_code == 200 and off.json()["reminder"]["days"] is None
    assert one(engagement, "ASK-1")["status"] == "sent"

    closed = req("POST", url(engagement, "ASK-1", "conclude"), "a_member", body=CONCLUSION)
    assert closed.status_code == 200, closed.text
    assert closed.json()["state"] == "resolved" and closed.json()["conclusion"]["result"] == "material_misstatement"
    found = one(engagement, "ASK-1")
    assert (found["status"], found["tab"]) == ("closed", "closed")
    assert found["conclusion"]["label"] == "Material misstatement" and found["conclusion"]["toFindings"] is True
    assert listed(engagement)["counts"] == {"review": 0, "awaiting": 0, "closed": 1}
    (audit,) = rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'request_resolved'")
    assert "SECRET-REASON" not in audit["m"] and json.loads(audit["m"])["result"] == "material_misstatement"

    # a second person closing it a moment later changes nothing
    again = req("POST", url(engagement, "ASK-1", "conclude"), "a_admin",
                body={"outcome": "no_issue", "reason": "Fine"})
    assert again.status_code == 409 and audit_count("request_resolved") == 1
    assert one(engagement, "ASK-1")["conclusion"]["result"] == "material_misstatement"


def test_refused_answers_write_nothing() -> None:
    engagement, _ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    send(engagement, "ASK-1", reminderDays=None)
    assert one(engagement, "ASK-1")["reminderDays"] is None
    for body in ({"outcome": "no_issue", "corrected": True, "reason": "x"}, {"outcome": "no_issue", "reason": "  "},
                 {"outcome": "misstatement", "corrected": False, "reason": "x"},
                 {"outcome": "no_issue", "reason": "x" * 2001}, {"outcome": "no_issue", "reason": "x", "result": "y"}):
        assert req("POST", url(engagement, "ASK-1", "conclude"), "a_member", body=body).status_code == 422
    assert req("PUT", url(engagement, "ASK-1", "reminder"), "a_member", body={"days": 2}).status_code == 422
    assert one(engagement, "ASK-1")["state"] == "requested" and audit_count("request_resolved") == 0


def test_old_resolve_still_works_and_shows_no_result() -> None:
    engagement, _ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    send(engagement, "ASK-1")
    assert req("POST", url(engagement, "ASK-1", "resolve"), "a_member", body={"note": "Uploaded"}).status_code == 200
    found = one(engagement, "ASK-1")
    assert found["tab"] == "closed" and found["conclusion"] is None and found["resolution"]["note"] == "Uploaded"


def test_another_org_and_an_archived_engagement() -> None:
    engagement, _ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    send(engagement, "ASK-1")
    assert req("GET", f"{BASE}/{engagement}/requests/list", "b_member").status_code == 404
    assert req("PUT", url(engagement, "ASK-1", "reminder"), "b_member", body={"days": 1}).status_code == 404
    assert req("POST", url(engagement, "ASK-1", "conclude"), "b_member", body=CONCLUSION).status_code == 404
    other, _ = engagement_with_contacts()
    assert listed(other)["items"] == []
    assert req("POST", url(other, "ASK-1", "conclude"), "a_member", body=CONCLUSION).status_code == 404
    rows("UPDATE engagements SET status = 'archived' WHERE id = $1::uuid", engagement)
    assert listed(engagement)["counts"]["awaiting"] == 1
    assert req("PUT", url(engagement, "ASK-1", "reminder"), "a_member", body={"days": 1}).status_code == 409
    assert req("POST", url(engagement, "ASK-1", "conclude"), "a_member", body=CONCLUSION).status_code == 409


def test_a_browser_cannot_take_an_inquiry_id_and_inquiry_is_an_origin() -> None:
    engagement, _ids = engagement_with_contacts()
    assert raise_draft(engagement, "ASK-INQ-1").status_code == 422
    made = req("POST", f"{BASE}/{engagement}/requests", "a_member",
               body={"id": "ASK-9", "type": "missing_document", "whatIsNeeded": "Please send the bill.",
                     "source": {"origin": "inquiry", "itemLabel": "Gas bills, Aug 2025"}})
    assert made.status_code == 201 and one(engagement, "ASK-9")["from"] == "inquiry"


def test_the_clients_portal_holds_none_of_the_teams_facts() -> None:
    engagement, ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1", client_contacts=[ids[DANA["email"]]])
    raise_draft(engagement, "ASK-2", client_contacts=[ids[DANA["email"]]])
    send(engagement, "ASK-1")
    send(engagement, "ASK-2", reminderDays=7)
    token = invited_client(engagement, ids[DANA["email"]])
    assert req("POST", url(engagement, "ASK-1", "conclude"), "a_member", body=CONCLUSION).status_code == 200
    assert req("GET", f"{BASE}/{engagement}/requests/list", token).status_code == 404
    assert req("POST", url(engagement, "ASK-2", "conclude"), token, body=CONCLUSION).status_code == 404
    answers = [portal_requests(engagement, token)]
    assert len(all_asks(answers[0])) == 2
    answers += [req("GET", f"{PORTAL}/engagements/{engagement}/requests/{a}/thread", token) for a in ("ASK-1", "ASK-2")]
    for answer in answers:
        assert answer.status_code == 200, answer.text
        for word in ("SECRET-REASON", "conclusion", "misstatement", "reminder", "assignee", "followUp"):
            assert word.lower() not in answer.text.lower(), word


def raw(engagement: str, ask_id: str, action: str, body: str) -> Any:
    return asyncio.run(_raw(url(engagement, ask_id, action), body))


async def _raw(path: str, body: str) -> Any:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        transport = httpx.ASGITransport(app=_app(engine), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            return await client.post(path, content=body, cookies={SESSION_COOKIE: "a_member"},
                                     headers={"Origin": ORIGIN, "content-type": "application/json"})
    finally:
        await engine.dispose()


def test_half_an_emoji_is_refused_and_the_zone_is_optional() -> None:
    engagement, _ids = engagement_with_contacts()
    raise_draft(engagement, "ASK-1")
    send(engagement, "ASK-1")
    for action, body in (("conclude", r'{"outcome":"no_issue","reason":"a\ud83d"}'),
                         ("conclude", r'{"outcome":"\ud83d","reason":"a"}'),
                         ("conclude", r'{"outcome":"no_issue","reason":"a\u0000"}'),
                         ("resolve", r'{"note":"a\ud83d"}'), ("resolve", r'{"link":"\ude00"}')):
        got = raw(engagement, "ASK-1", action, body)
        assert got.status_code == 422 and got.json()["detail"][0]["type"] == "string_unicode", (action, body, got.text)
    assert one(engagement, "ASK-1")["state"] == "requested"
    for tz in ("America/Chicago", "Nowhere/At_All", ""):
        got = req("GET", f"{BASE}/{engagement}/requests/list?tz={tz}", "a_member")
        assert got.status_code == 200 and got.json()["items"][0]["followUpOn"]
    assert raw(engagement, "ASK-1", "resolve", r'{"note":"\ud83d\ude00"}').status_code == 200  # a whole one is fine
