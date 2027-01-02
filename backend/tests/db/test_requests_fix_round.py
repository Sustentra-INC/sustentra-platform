"""Requests (PRO-196): who is emailed, replies racing a send, and what the client portal shows."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from backend.app.api import request_replies as rr
from backend.app.services import request_reply_service as replies
from backend.tests.db.test_client_portal import (  # noqa: F401 - the autouse fixtures
    BASE,
    DANA,
    MAILS,
    PORTAL,
    SAM,
    _app,
    _send,
    all_asks,
    clear_mail,
    engagement_with_contacts,
    invited_client,
    pdf_file,
    portal_requests,
    raise_and_send,
    req,
    rows,
    seeded,
    uploads,
)
from backend.tests.db.test_request_notifications import COLLEAGUE, seed_people

MESSAGE = {"subject": "FIRST SUBJECT", "body": "FIRST TEXT"}


def post(engagement: str, path: str, **body: Any) -> Any:
    response = req("POST", f"{BASE}/{engagement}/requests{path}", "a_member", body=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def send(engagement: str, **body: Any) -> Any:
    return post(engagement, "/send", askIds=["ASK-1"], **body)


def to(*ids: str) -> list[dict[str, str]]:
    return [{"contactId": i} for i in ids]


def mailed() -> list[str]:
    """Who has been emailed since the last call."""

    out = sorted(recipient for _, recipient, _ in MAILS)
    MAILS.clear()
    return out


def team_reply(engagement: str, **data: str) -> Any:
    response = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", data={"body": "Noted.", **data})
    assert response.status_code == 201, response.text
    return response.json()


def ask_of(engagement: str) -> dict[str, Any]:
    (row,) = rows("SELECT payload::text AS p FROM workpaper_items WHERE engagement_id = $1::uuid AND item_key = 'ASK-1'",
                  engagement)
    return json.loads(row["p"])


def status_of(engagement: str) -> str:
    return req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member").json()["ask"]["status"]


def two_clients() -> tuple[str, str, str, str, str]:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1", send=False)
    dana, sam = ids[DANA["email"]], ids[SAM["email"]]
    dana_token = invited_client(engagement, dana)
    invited_client(engagement, sam, SAM["email"])
    MAILS.clear()
    return engagement, dana, sam, dana_token, SAM["email"]


def test_after_a_send_again_only_the_last_recipients_are_emailed() -> None:
    engagement, dana, sam, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    assert mailed() == [DANA["email"]]
    send(engagement, subject="Second", body="Second text", recipients=to(sam), again=True)
    assert mailed() == [SAM["email"]]
    team_reply(engagement)
    assert mailed() == [SAM["email"]]
    post(engagement, "/ASK-1/follow-up")  # the reminder to the client
    assert mailed() == [SAM["email"]]
    # Dana keeps the request in the portal
    assert [a["id"] for a in all_asks(portal_requests(engagement, dana_token))] == ["ASK-1"]

    send(engagement, subject="Third", body="Both", recipients=to(dana, sam), again=True)
    assert mailed() == [DANA["email"], SAM["email"]]
    send(engagement, subject="Fourth", body="Dana only", recipients=to(dana), again=True)
    assert mailed() == [DANA["email"]]
    team_reply(engagement)
    assert mailed() == [DANA["email"]]


def test_a_first_send_emails_only_the_ticked_contacts_then_and_later() -> None:
    engagement, dana, sam, dana_token, _ = two_clients()
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [dana]}).status_code == 200  # tagged, as Ask Sustentra does, and not ticked
    MAILS.clear()
    first = send(engagement, **MESSAGE, recipients=to(sam))
    assert mailed() == [SAM["email"]]
    assert [r["contact_id"] for r in first["email_results"][0]["recipients"]] == [sam]
    assert [a["id"] for a in all_asks(portal_requests(engagement, dana_token))] == ["ASK-1"]
    assert rows("SELECT email_status FROM notifications n JOIN users u ON u.id = n.user_id "
                "WHERE n.kind = 'request_sent' AND u.email = $1", DANA["email"])[0]["email_status"] == "not_sent"
    team_reply(engagement)
    assert mailed() == [SAM["email"]]
    post(engagement, "/ASK-1/follow-up")
    assert mailed() == [SAM["email"]]


def test_record_as_sent_emails_nobody_and_the_contacts_it_names_are_the_last_recipients() -> None:
    engagement, dana, sam, _, _ = two_clients()
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [dana]}).status_code == 200
    first = send(engagement, sentTo=[dana])
    assert mailed() == [] and first["emails_queued"] == 0 and first["email_results"][0]["queued"] is False
    again = send(engagement, sentTo=[sam], again=True)
    assert mailed() == [] and again["emails_queued"] == 0
    team_reply(engagement)
    assert mailed() == [SAM["email"]]


def test_recorded_as_sent_with_nobody_ticked_emails_nobody_later() -> None:
    engagement, dana, sam, _, _ = two_clients()
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [dana]}).status_code == 200
    MAILS.clear()
    send(engagement, sentTo=[])
    team_reply(engagement)
    post(engagement, "/ASK-1/follow-up")
    assert mailed() == []
    send(engagement, **MESSAGE, recipients=to(sam), again=True)  # a later send names who is emailed from then on
    team_reply(engagement)
    assert mailed() == [SAM["email"], SAM["email"]]


@pytest.mark.parametrize("nobody", [{"sentTo": []}, {}])
def test_recorded_as_sent_again_with_nobody_ticked_emails_nobody_later(nobody: dict[str, Any]) -> None:
    engagement, dana, sam, _, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    mailed()
    send(engagement, **nobody, again=True)
    team_reply(engagement)
    post(engagement, "/ASK-1/follow-up")
    assert mailed() == []
    assert ask_of(engagement)["sentTo"] == [{"contactId": dana, "name": DANA["name"]}]  # who it did go to stays

    send(engagement, sentTo=[sam], again=True)  # ticked again: exactly those
    team_reply(engagement)
    assert mailed() == [SAM["email"]]


def test_a_request_with_no_recorded_recipients_emails_its_tagged_contacts_as_before() -> None:
    engagement, dana, _, _, _ = two_clients()
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"client_contacts": [dana]}).status_code == 200
    send(engagement)
    assert mailed() == []
    team_reply(engagement)
    assert mailed() == [DANA["email"]]


@pytest.mark.parametrize("end", ["resolve", "withdraw"])
def test_reopening_emails_the_assignee_and_not_the_client(end: str) -> None:
    seed_people()
    engagement, dana, _, _, _ = two_clients()
    assert req("POST", f"{BASE}/{engagement}/members", "a_member",
               body={"user_id": str(COLLEAGUE)}).status_code == 201
    assert req("PATCH", f"{BASE}/{engagement}/requests/ASK-1/people", "a_member",
               body={"assignees": [str(COLLEAGUE)], "client_contacts": [dana]}).status_code == 200
    send(engagement, **MESSAGE, recipients=to(dana))
    post(engagement, f"/ASK-1/{end}", **({"reason": "no longer needed"} if end == "withdraw" else {}))
    MAILS.clear()
    post(engagement, "/ASK-1/reopen")
    (assignee,) = rows("SELECT email FROM users WHERE id = $1::uuid", str(COLLEAGUE))
    assert mailed() == [assignee["email"]]
    notices = rows("SELECT email_status FROM notifications WHERE kind = 'request_reopened'")
    assert sorted(r["email_status"] == "not_sent" for r in notices) == [False, True]  # the client's is in the app only


def test_send_again_keeps_the_first_message_and_the_reminder() -> None:
    engagement, dana, _, _, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana), reminderDays=None)
    send(engagement, subject="SECOND", body="SECOND TEXT", recipients=to(dana), again=True)
    ask = ask_of(engagement)
    assert ask["sentMessage"]["body"] == "FIRST TEXT" and ask["reminder"]["days"] is None
    assert [s["body"] for s in ask["sends"]] == ["FIRST TEXT", "SECOND TEXT"]


def test_a_send_again_from_an_out_of_date_page_is_refused() -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    seen = ask_of(engagement)["history"][-1]["at"]
    url = f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies"
    assert req("POST", url, dana_token, data={"body": "Here it is."}).status_code == 201
    stale = req("POST", f"{BASE}/{engagement}/requests/send", "a_member",
                body={"askIds": ["ASK-1"], "again": True, "seenActivityAt": seen})
    assert (stale.status_code, stale.json()["detail"]) == (409, "Reload the page to see the current requests.")
    assert status_of(engagement) == "awaiting_review"
    latest = req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member").json()["ask"]["lastActivityAt"]
    send(engagement, again=True, seenActivityAt=latest)


def test_a_reply_whose_upload_outlasts_a_send_again_is_still_the_latest_move(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    store = rr._store

    def slow(*args: Any) -> Any:
        time.sleep(2)
        return store(*args)

    monkeypatch.setattr(rr, "_store", slow)

    async def both() -> tuple[Any, Any]:
        reply = asyncio.create_task(_send("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies",
                                          dana_token, data={"body": "here"}, files=[pdf_file()]))
        await asyncio.sleep(0.8)  # the reply's transaction has begun
        again = await _send("POST", f"{BASE}/{engagement}/requests/send", "a_member",
                            body={"askIds": ["ASK-1"], "again": True})
        return await reply, again

    reply, again = asyncio.run(both())
    assert (reply.status_code, again.status_code) == (201, 200), (reply.text, again.text)
    assert status_of(engagement) == "awaiting_review"


def test_a_reply_arriving_while_a_send_again_is_in_progress_waits_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    seen = ask_of(engagement)["history"][-1]["at"]
    activity, paused = replies.activity, []

    async def pause_after_the_check(*args: Any, **kwargs: Any) -> Any:
        found = await activity(*args, **kwargs)
        if not paused:  # the send's own out-of-date check: it has looked and not yet written
            paused.append(True)
            await asyncio.sleep(1.5)
        return found

    monkeypatch.setattr(replies, "activity", pause_after_the_check)

    async def both() -> tuple[Any, Any]:
        again = asyncio.create_task(_send("POST", f"{BASE}/{engagement}/requests/send", "a_member",
                                          body={"askIds": ["ASK-1"], "again": True, "seenActivityAt": seen}))
        await asyncio.sleep(0.5)
        reply = await _send("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", dana_token,
                            data={"body": "here"})
        return await again, reply

    again, reply = asyncio.run(both())
    assert (again.status_code, reply.status_code) == (200, 201), (again.text, reply.text)
    assert status_of(engagement) == "awaiting_review"  # never sent over without anyone having seen it


def test_a_client_reply_while_closed_shows_response_received_after_a_reopen() -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    post(engagement, "/ASK-1/resolve")
    url = f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies"
    assert req("POST", url, dana_token, data={"body": "Late answer."}).status_code == 201
    assert status_of(engagement) == "closed"
    post(engagement, "/ASK-1/reopen")
    assert status_of(engagement) == "awaiting_review"


def test_a_hidden_client_response_moves_nothing_the_client_sees() -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    (before,) = all_asks(portal_requests(engagement, dana_token))
    team_reply(engagement, clientResponse="true")
    assert status_of(engagement) == "awaiting_review"
    (after,) = all_asks(portal_requests(engagement, dana_token))
    assert (after["status"], after["lastActivityAt"]) == (before["status"], before["lastActivityAt"])
    thread = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", dana_token).json()
    assert thread["request"]["lastActivityAt"] == before["lastActivityAt"]


def test_a_client_reply_still_uploading_when_the_request_is_withdrawn_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, dana, _, dana_token, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    store = rr._store

    def slow(*args: Any) -> Any:
        time.sleep(2)
        return store(*args)

    monkeypatch.setattr(rr, "_store", slow)

    async def both() -> tuple[Any, Any]:
        reply = asyncio.create_task(_send("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies",
                                          dana_token, data={"body": "here"}, files=[pdf_file()]))
        await asyncio.sleep(0.8)
        withdrawn = await _send("POST", f"{BASE}/{engagement}/requests/ASK-1/withdraw", "a_member",
                                body={"reason": "no longer needed"})
        return await reply, withdrawn

    reply, withdrawn = asyncio.run(both())
    assert withdrawn.status_code == 200, withdrawn.text
    assert (reply.status_code, reply.json()) == (409, {"detail": "request_withdrawn"})
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    post(engagement, "/ASK-1/reopen")
    assert status_of(engagement) == "awaiting_client"


@pytest.mark.parametrize("end", ["resolve", "withdraw"])
def test_a_request_full_of_kept_messages_can_still_be_ended_and_reopened(end: str) -> None:
    engagement, dana, _, _, _ = two_clients()
    send(engagement, **MESSAGE, recipients=to(dana))
    rows("UPDATE workpaper_items SET payload = jsonb_set(payload, '{padding}', to_jsonb(repeat('x', $1::int))) "
         "WHERE engagement_id = $2::uuid AND item_key = 'ASK-1'", 32 * 1024, engagement)
    refused = req("POST", f"{BASE}/{engagement}/requests/send", "a_member", body={"askIds": ["ASK-1"], "again": True})
    assert refused.status_code == 422, refused.text
    post(engagement, f"/ASK-1/{end}", **({"reason": "no longer needed"} if end == "withdraw" else {}))
    post(engagement, "/ASK-1/reopen")
