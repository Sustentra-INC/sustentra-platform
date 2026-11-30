# ruff: noqa: F811
"""BE-8b: the client's "Done" button through the real app and Postgres RLS.

Done, the repeat inside 10 minutes (one event, no second notification), a Done after something new, the counts since
the last Done, the 404s (another client, another org, a revoked client, a team user), the note never in the audit
log, the hourly limit, hostile input, the team's ``lastDoneAt`` and the client's own ``lastDoneAt``.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.app.services import client_portal_service as portal_service
from backend.tests.db.test_client_portal import (  # noqa: F401 - fixtures are autouse
    BASE,
    DANA,
    PORTAL,
    SAM,
    audit_count,
    clear_mail,
    engagement_with_contacts,
    invite_url,
    invited_client,
    pdf_file,
    pytestmark,
    raise_and_send,
    req,
    rows,
    seeded,
    uploads,
)
from backend.tests.db.test_engagements import ORG_A


def done(engagement: str, token: str, body: Any = None) -> Any:
    return req("POST", f"{PORTAL}/engagements/{engagement}/done", token, body=body)


def upload(engagement: str, token: str, name: str = "bill.pdf") -> None:
    assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file(name)]).status_code == 201


def reply(engagement: str, token: str) -> None:
    assert req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token,
               data={"body": "here"}).status_code == 201


@pytest.fixture
def scene() -> tuple[str, dict[str, str], str]:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    return engagement, ids, invited_client(engagement, ids[DANA["email"]])


def events() -> list[Any]:
    return rows("SELECT * FROM client_done_events ORDER BY created_at, id")


def test_done_records_once_and_a_repeat_is_the_same_done(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    upload(engagement, token)
    reply(engagement, token)
    first = done(engagement, token)
    assert first.status_code == 200, first.text
    body = first.json()
    assert set(body) == {"doneAt", "uploadsSinceLastDone", "repliesSinceLastDone"}
    assert (body["uploadsSinceLastDone"], body["repliesSinceLastDone"]) == (1, 1)
    assert body["doneAt"].endswith("Z")
    again = done(engagement, token)  # a double click
    assert (again.status_code, again.json()) == (200, body)
    assert len(events()) == 1 and audit_count("client_done") == 1
    (event,) = events()
    assert (event["org_id"], event["upload_count"], event["reply_count"], event["note"]) == (ORG_A, 1, 1, None)


def test_a_first_done_with_nothing_sent_is_recorded_with_zero_counts(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    made = done(engagement, token, {})
    assert (made.status_code, made.json()["uploadsSinceLastDone"], made.json()["repliesSinceLastDone"]) == (200, 0, 0)
    assert len(events()) == 1


def test_a_done_after_something_new_records_anew_with_only_the_new_counts(
        scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    upload(engagement, token)
    first = done(engagement, token).json()
    upload(engagement, token, "second.pdf")
    reply(engagement, token)
    second = done(engagement, token)
    assert second.status_code == 200
    assert (second.json()["uploadsSinceLastDone"], second.json()["repliesSinceLastDone"]) == (1, 1)
    assert second.json()["doneAt"] > first["doneAt"]
    assert len(events()) == 2 and audit_count("client_done") == 2
    assert done(engagement, token).json() == second.json()  # and that one is idempotent in turn


def test_a_repeat_after_ten_minutes_with_nothing_new_is_a_new_done(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    first = done(engagement, token).json()
    rows("UPDATE client_done_events SET created_at = now() - interval '11 minutes'")
    second = done(engagement, token)
    assert second.status_code == 200 and second.json()["doneAt"] > first["doneAt"]
    assert (second.json()["uploadsSinceLastDone"], second.json()["repliesSinceLastDone"]) == (0, 0)
    assert len(events()) == 2


def test_the_audit_event_has_ids_and_counts_and_never_the_note(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    marker = "NOTE-MARKER-QUOKKA-9921"
    upload(engagement, token)
    assert done(engagement, token, {"note": f"  {marker}  "}).status_code == 200
    (event,) = events()
    assert event["note"] == marker  # stored trimmed, in the table only
    (audit,) = rows("SELECT * FROM audit_logs WHERE event_type = 'client_done'")
    assert audit["engagement_id"] == uuid.UUID(engagement)
    text = " ".join(str(v) for v in audit.values())
    assert marker not in text and "note" not in str(audit["metadata"])
    import json
    meta = json.loads(audit["metadata"]) if isinstance(audit["metadata"], str) else audit["metadata"]
    assert set(meta) == {"done_id", "upload_count", "reply_count"} and meta["upload_count"] == 1
    assert marker not in " ".join(str(r["metadata"]) for r in rows("SELECT metadata FROM audit_logs"))


def test_the_activity_log_shows_the_sentence(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    done(engagement, token)
    feed = req("GET", f"{BASE}/{engagement}/activity", "a_member")
    assert feed.status_code == 200, feed.text
    item = next(i for i in feed.json()["items"] if i["event_type"] == "client_done")
    assert item["summary"].endswith(" marked their uploads as done") and "Dana" in item["summary"]
    assert item["label"] == "Client marked uploads as done"


def test_another_client_another_org_revoked_and_team_users_get_404(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, ids, token = scene
    other_engagement, _ = engagement_with_contacts("b_member", contacts=[{"name": "Zed", "email": "zed@other.test"}])
    second, ids2 = engagement_with_contacts(contacts=[SAM], name="FY2025")  # Dana is not on this one
    assert done(second, token).status_code == 404  # another engagement of the same org
    assert done(other_engagement, token).status_code == 404  # another org's
    for hostile in (str(uuid.uuid4()), "x" * 3000, "%E2%82%AC"):
        assert done(hostile, token).status_code in (404, 414), hostile
    # a team user, whatever the engagement
    for team in ("a_member", "a_admin", "provider"):
        for target in (engagement, second):
            refused = done(target, team)
            assert (refused.status_code, refused.json()) == (404, {"detail": "not_found"}), (team, target)
    # Sam is a client of another engagement only
    sam_token = invited_client(second, ids2[SAM["email"]], SAM["email"])
    assert done(engagement, sam_token).status_code == 404
    assert done(second, sam_token).status_code == 200
    # revoked: the very next request, same session (Dana keeps a second engagement, so her session lives on)
    keep, keep_ids = engagement_with_contacts(contacts=[DANA], name="FY2026")
    assert req("POST", invite_url(keep, keep_ids[DANA["email"]])).status_code == 201
    assert done(engagement, token).status_code == 200
    assert req("DELETE", invite_url(engagement, ids[DANA["email"]], "access")).status_code == 204
    assert done(engagement, token).status_code == 404
    assert done(keep, token).status_code == 200
    assert len(events()) == 3  # Dana's two and Sam's one; no row for any refusal
    assert req("POST", f"{PORTAL}/engagements/{engagement}/done", None, body={}).status_code == 401


def test_done_is_refused_on_an_archived_engagement(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    assert req("PATCH", f"{BASE}/{engagement}", "a_member", body={"status": "archived"}).status_code == 200
    refused = done(engagement, token)
    assert (refused.status_code, refused.json()) == (409, {"detail": "engagement_archived"})
    assert events() == []


def test_twenty_dones_an_hour_then_429(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    user = rows("SELECT id FROM users WHERE email = $1", DANA["email"])[0]["id"]
    rows("INSERT INTO client_done_events (org_id, engagement_id, user_id, created_at) "
         "SELECT $1, $2, $3, now() - interval '30 minutes' FROM generate_series(1, 19)",
         ORG_A, uuid.UUID(engagement), user)
    assert done(engagement, token).status_code == 200  # the 20th
    upload(engagement, token)
    refused = done(engagement, token)  # the 21st would be recorded: refused
    assert (refused.status_code, refused.json()) == (429, {"detail": "too_many_requests"})
    assert 1 <= int(refused.headers["Retry-After"]) <= 3600
    assert len(events()) == 20 and audit_count("client_done") == 1
    # the limit is per client: Sam is not held back
    sam = invited_client(engagement, req_sam(engagement), SAM["email"])
    assert done(engagement, sam).status_code == 200
    # an hour later it opens again
    rows("UPDATE client_done_events SET created_at = created_at - interval '2 hours'")
    assert done(engagement, token).status_code == 200


def req_sam(engagement: str) -> str:
    made = req("GET", f"{BASE}/{engagement}", "a_member").json()
    return next(c["id"] for c in made["settings"]["clientContacts"] if c["email"] == SAM["email"])


def test_hostile_bodies(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    assert done(engagement, token, {"note": "x" * 2001}).json() == {"detail": "note_too_long"}
    assert done(engagement, token, {"note": "é" * 2001}).status_code == 422
    assert done(engagement, token, {"note": 123}).json() == {"detail": "invalid_note"}
    assert done(engagement, token, {"note": "a\x00b"}).json() == {"detail": "invalid_note"}
    assert done(engagement, token, ["note"]).json() == {"detail": "invalid_body"}
    assert req("POST", f"{PORTAL}/engagements/{engagement}/done", token, data={"note": "x"}).status_code in (415, 422)
    assert events() == []
    ok = done(engagement, token, {"note": "😀 ünïcode " + "é" * 1990, "extra": {"a": 1}})  # exactly 2000 characters
    assert ok.status_code == 200 and len(events()[0]["note"]) == 2000
    rows("DELETE FROM client_done_events")
    assert done(engagement, token, {"note": "   "}).status_code == 200  # a blank note is no note
    assert events()[0]["note"] is None
    # no body at all
    rows("DELETE FROM client_done_events")
    assert req("POST", f"{PORTAL}/engagements/{engagement}/done", token).status_code == 200


def test_the_team_and_the_client_see_last_done_at(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, ids, token = scene
    contacts = {c["email"]: c for c in req("GET", f"{BASE}/{engagement}", "a_member").json()["settings"]["clientContacts"]}
    assert contacts[DANA["email"]]["portal"]["lastDoneAt"] is None  # never
    assert contacts[SAM["email"]]["portal"]["lastDoneAt"] is None  # never invited
    assert req("GET", f"{PORTAL}/engagements", token).json()["items"][0]["lastDoneAt"] is None
    stamp = done(engagement, token).json()["doneAt"]
    contacts = {c["email"]: c for c in req("GET", f"{BASE}/{engagement}", "a_member").json()["settings"]["clientContacts"]}
    assert contacts[DANA["email"]]["portal"]["lastDoneAt"] == stamp
    assert contacts[SAM["email"]]["portal"]["lastDoneAt"] is None
    assert req("GET", f"{PORTAL}/engagements", token).json()["items"][0]["lastDoneAt"] == stamp
    # the arrivals feed and the Requests tree are unchanged: no Done in them
    for tail in ("requests/tree?tab=documents", "evidence/arrivals"):
        tree = req("GET", f"{BASE}/{engagement}/{tail}", "a_member")
        assert tree.status_code == 200 and "lastDoneAt" not in tree.text, tail


def test_the_hook_is_called_with_kind_client_done(scene: tuple[str, dict[str, str], str],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """One call per recorded Done and none for a repeat (the unit of the hook is the recorded event)."""

    engagement, _ids, token = scene
    calls: list[str] = []

    async def spy(db: Any, engagement: Any, user: Any, *, kind: str, ask_id: str | None = None) -> None:
        calls.append(kind)

    # the app runs in this process (ASGI transport), so the patched hook is the one it calls
    monkeypatch.setattr(portal_service, "on_client_activity", spy)
    done(engagement, token)
    done(engagement, token)
    assert calls == ["client_done"]



def test_files_on_replies_count_as_uploads(scene: tuple[str, dict[str, str], str]) -> None:
    engagement, _ids, token = scene
    upload(engagement, token)
    made = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "two files"},
               files=[pdf_file("a.pdf"), pdf_file("b.pdf")])
    assert made.status_code == 201, made.text
    body = done(engagement, token).json()
    assert (body["uploadsSinceLastDone"], body["repliesSinceLastDone"]) == (3, 1)
    assert events()[0]["upload_count"] == 3


def test_an_event_that_commits_late_with_an_old_timestamp_is_still_counted(
        scene: tuple[str, dict[str, str], str]) -> None:
    """An upload that began before a Done and committed after it has an audit time older than the Done. The next
    Done must still count it (counts are differences of running totals, not time comparisons)."""

    engagement, _ids, token = scene
    first = done(engagement, token).json()
    assert first["uploadsSinceLastDone"] == 0
    user = rows("SELECT id FROM users WHERE email = $1", DANA["email"])[0]["id"]
    rows("INSERT INTO audit_logs (org_id, actor_user_id, actor_role, event_type, target_type, target_id, "
         "metadata, created_at) VALUES ($1, $2, 'client', 'client_upload', 'engagement', $3, "
         "'{\"file_count\": 2}'::jsonb, now() - interval '1 hour')", ORG_A, user, engagement)
    second = done(engagement, token)  # inside the 10 minutes, but something new arrived
    assert second.status_code == 200 and second.json()["uploadsSinceLastDone"] == 2
    assert second.json()["doneAt"] > first["doneAt"] and len(events()) == 2


async def _raw_post(url: str, token: str | None, content: Any) -> Any:
    from backend.app.core import db
    from backend.app.services.sessions import SESSION_COOKIE
    from backend.tests.db.test_client_portal import APP_URL, ORIGIN, _app, httpx

    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        transport = httpx.ASGITransport(app=_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            return await client.post(url, content=content, cookies={SESSION_COOKIE: token} if token else None,
                                     headers={"Origin": ORIGIN, "Content-Type": "application/json"})
    finally:
        await engine.dispose()


def test_the_body_is_read_after_the_denial(scene: tuple[str, dict[str, str], str]) -> None:
    import asyncio

    engagement, _ids, token = scene
    url = f"{PORTAL}/engagements/{engagement}/done"
    for who in ("a_member", "a_admin", "provider"):  # malformed JSON from a non-client is still the denial
        assert asyncio.run(_raw_post(url, who, b"{not json")).status_code == 404, who
    assert asyncio.run(_raw_post(url, None, b"{not json")).status_code == 401
    garbled = asyncio.run(_raw_post(url, token, b"{not json"))
    assert (garbled.status_code, garbled.json()) == (422, {"detail": "invalid_body"})
    assert events() == []


def test_an_oversize_body_is_413_declared_or_chunked(scene: tuple[str, dict[str, str], str]) -> None:
    import asyncio

    engagement, _ids, token = scene
    url = f"{PORTAL}/engagements/{engagement}/done"
    big = b'{"note": "' + b"x" * (17 * 1024) + b'"}'
    declared = asyncio.run(_raw_post(url, token, big))  # httpx sends a Content-Length
    assert (declared.status_code, declared.json()) == (413, {"detail": "body_too_large"})

    async def chunks() -> Any:  # no Content-Length: sent chunked
        for _ in range(40):
            yield b"x" * 1024

    chunked = asyncio.run(_raw_post(url, token, chunks()))
    assert (chunked.status_code, chunked.json()) == (413, {"detail": "body_too_large"})
    assert asyncio.run(_raw_post(url, "a_member", big)).status_code == 404  # the denial still comes first
    assert events() == []
