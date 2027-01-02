# ruff: noqa: F811
"""BE-8: the client portal through the real app and Postgres RLS.

Invite, accept, sign in (password + OTP), list, thread, reply, upload; a client with two engagements; another org's
engagement; drafts and comments never shown; revoking on the next request; a team email that cannot become a client;
hostile input; and the central denial: every route of the app, called by a real client session, is a 404 unless it is
the portal's (or the two session routes).

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api import documents as documents_api
from backend.app.core import db
from backend.app.core.config import Settings
from backend.app.core.security_primitives import hash_password, hash_token
from backend.app.main import create_app
from backend.app.repositories.document_repository import PostgresDocumentRepository
from backend.app.services import client_portal_service as portal
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.otp_delivery import (
    get_client_invite_sender,
    get_invite_sender,
    get_otp_sender,
    get_task_email_sender,
)
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_ADMIN,
    A_MEMBER,
    APP_URL,
    BASE,
    ORG_A,
    ORG_B,
    ORIGIN,
    _admin,
    asyncpg,
    call,
    create,
    httpx,
    pytestmark,
    seeded,
)
from backend.tests.db.test_request_replies import (  # noqa: F401 - `uploads` is an autouse fixture
    PDF,
    pdf_file,
    raise_and_send,
    uploads,
)

PASSWORD = "violet tractor sings at dawn"
DANA = {"name": "Dana Reyes", "email": "dana@client.test"}
SAM = {"name": "Sam Ortiz", "email": "sam@client.test"}
PORTAL = "/api/v1/portal"
INVITES: list[tuple[str, str]] = []
OTPS: list[tuple[str, str]] = []
MAILS: list[tuple[str, str, dict[str, Any]]] = []  # task / request-notice emails: (template, to, variables)
MAIL_FAILS = {"on": False}  # True: the sender reports a failed delivery (a mailbox that bounces)


def _task_sender(template: str, to: str, variables: dict[str, Any]) -> bool:
    if MAIL_FAILS["on"]:
        return False
    MAILS.append((template, to, variables))
    return True


@pytest.fixture(autouse=True)
def clear_mail() -> None:
    INVITES.clear()
    OTPS.clear()
    MAILS.clear()
    MAIL_FAILS["on"] = False


def _app(engine: Any) -> Any:
    app = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
    sessionmaker = db.build_sessionmaker(engine)

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session, session.begin():
            yield session

    app.dependency_overrides[db.get_db_session] = session_dep
    app.dependency_overrides[db.get_sessionmaker_dependency] = lambda: sessionmaker
    app.dependency_overrides[get_client_invite_sender] = lambda: lambda to, link: INVITES.append((to, link))
    app.dependency_overrides[get_invite_sender] = lambda: lambda to, link: INVITES.append((to, link))
    app.dependency_overrides[get_otp_sender] = lambda: lambda to, code: OTPS.append((to, code))
    app.dependency_overrides[get_task_email_sender] = lambda: _task_sender
    return app


async def _send(method: str, path: str, token: str | None, *, body: Any = None, data: dict[str, str] | None = None,
                files: list[tuple[str, bytes, str]] | None = None, headers: dict[str, str] | None = None,
                multipart: bool = False, file_field: str = "files") -> Any:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        transport = httpx.ASGITransport(app=_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            kwargs: dict[str, Any] = {}
            if multipart or files is not None or data is not None:
                parts: list[Any] = [(name, (None, value)) for name, value in (data or {}).items()]
                parts += [(file_field, f) for f in files or []]
                kwargs["files"] = parts or [("note", (None, ""))]
            elif body is not None:
                kwargs["json"] = body
            return await client.request(method, path, cookies={SESSION_COOKIE: token} if token else None,
                                        headers={"Origin": ORIGIN, **(headers or {})}, **kwargs)
    finally:
        await engine.dispose()


def req(method: str, path: str, token: str | None = "a_member", **kw: Any) -> Any:
    return asyncio.run(_send(method, path, token, **kw))


def rows(sql: str, *args: Any) -> list[Any]:
    return asyncio.run(_admin(sql, *args))


# --- fixtures of the scenario ------------------------------------------------------------------

def engagement_with_contacts(token: str = "a_member", contacts: list[dict[str, str]] | None = None,
                             **fields: Any) -> tuple[str, dict[str, str]]:
    settings = {"facilities": [{"facilityId": "F1", "name": "Kent Cannery"}],
                "clientContacts": contacts if contacts is not None else [DANA, SAM]}
    made = create(token, settings=settings, **fields)
    ids = {c["email"]: c["id"] for c in made["settings"]["clientContacts"]}
    return made["id"], ids


def invite_url(engagement: str, contact: str, tail: str = "invite") -> str:
    return f"{BASE}/{engagement}/client-contacts/{contact}/{tail}"


def token_from(email: str) -> str:
    link = next(link for to, link in reversed(INVITES) if to == email)
    return parse_qs(urlparse(link).query)["token"][0]


def session_for(email: str, name: str | None = None) -> str:
    """A session for the user with this email (what a sign-in would create)."""

    name = name or f"s-{email}"
    user = rows("SELECT id, org_id FROM users WHERE email = $1", email)[0]
    now = datetime.now(UTC)
    rows("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
         "VALUES ($1, $2, $3, $4, $5, $4)", user["id"], user["org_id"], hash_token(name), now, now + timedelta(days=1))
    return name


def invited_client(engagement: str, contact: str, email: str = DANA["email"]) -> str:
    """Invite, accept the invite, and return a session for the client."""

    sent = req("POST", invite_url(engagement, contact))
    assert sent.status_code in (200, 201), sent.text
    accepted = req("POST", "/api/v1/auth/invite/accept", None, body={"token": token_from(email), "password": PASSWORD})
    assert accepted.status_code == 200, accepted.text
    return session_for(email)


def portal_requests(engagement: str, token: str) -> Any:
    return req("GET", f"{PORTAL}/engagements/{engagement}/requests", token)


def all_asks(response: Any) -> list[dict[str, Any]]:
    return [r for g in response.json()["groups"] for r in g["requests"]]


def audit_count(event: str) -> int:
    return len(rows("SELECT 1 FROM audit_logs WHERE event_type = $1", event))


# --- the whole flow -----------------------------------------------------------------------------

def test_invite_accept_sign_in_list_thread_reply_upload() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    contact = ids[DANA["email"]]

    sent = req("POST", invite_url(engagement, contact))
    assert sent.status_code == 201, sent.text
    assert sent.json()["portal"]["status"] == "invited" and sent.json()["contactId"] == contact
    assert [to for to, _ in INVITES] == [DANA["email"]]
    assert urlparse(INVITES[0][1]).path == "/invite/accept"

    # the client user is made in the auditor's org, with a client membership of this engagement only
    user = rows("SELECT id, org_id, role, status FROM users WHERE email = $1", DANA["email"])[0]
    assert (user["org_id"], user["role"], user["status"]) == (ORG_A, "client", "invited")
    member = rows("SELECT access, contact_id, removed_at FROM engagement_members WHERE user_id = $1", user["id"])
    assert [(m["access"], m["contact_id"], m["removed_at"]) for m in member] == [("client", contact, None)]

    accepted = req("POST", "/api/v1/auth/invite/accept", None, body={"token": token_from(DANA["email"]),
                                                                       "password": PASSWORD})
    assert accepted.status_code == 200

    # sign in: the same password + email code
    login = req("POST", "/api/v1/auth/login", None, body={"email": DANA["email"], "password": PASSWORD,
                                                          "org_slug": "acme"})
    assert login.status_code == 200, login.text
    verify = req("POST", "/api/v1/auth/login/verify", None, body={
        "challenge_id": login.json()["challenge_id"], "code": OTPS[-1][1]})
    assert verify.status_code == 200, verify.text
    token = verify.cookies[SESSION_COOKIE]
    me = req("GET", "/api/v1/auth/me", token)
    assert me.status_code == 200 and me.json()["role"] == "client" and me.json()["home"] == "/portal"
    assert "home" not in req("GET", "/api/v1/auth/me", "a_member").json()  # the others' answer is unchanged

    listed = req("GET", f"{PORTAL}/engagements", token)
    assert listed.status_code == 200
    assert listed.json()["items"] == [{
        "id": engagement, "name": "FY2024 GHG verification", "clientName": "Acme Foods",
        "periodStart": "2024-01-01", "periodEnd": "2024-12-31", "status": "active", "auditorName": "Acme",
        "lastDoneAt": None}]

    asks = portal_requests(engagement, token)
    assert asks.status_code == 200
    (ask,) = all_asks(asks)
    assert ask["id"] == "ASK-1" and ask["title"] == "August gap" and ask["text"] == "Please explain the August gap"
    assert ask["status"] == "awaiting_client" and ask["replyCount"] == 0
    assert set(ask) == {"id", "requestNumber", "title", "text", "type", "status", "createdAt", "sentAt",
                        "lastActivityAt", "replyCount", "fileCount"}

    thread = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token)
    assert thread.status_code == 200 and thread.json()["replies"] == []

    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token,
                data={"body": "Here is the bill."}, files=[pdf_file()])
    assert reply.status_code == 201, reply.text
    made = reply.json()
    assert made["kind"] == "client" and made["mine"] is True and made["body"] == "Here is the bill."
    assert [f["name"] for f in made["files"]] == ["modesto_gas_aug_2025.pdf"]
    assert "authorUserId" not in made

    # the team sees it as the client's, and the request is awaiting review
    team = req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member").json()
    assert [r["authorKind"] for r in team["replies"]] == ["client"] and team["ask"]["status"] == "awaiting_review"
    assert all_asks(portal_requests(engagement, token))[0]["status"] == "awaiting_review"

    # the client reads and downloads its own file
    file = made["files"][0]
    base = f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies/{made['id']}/files/{file['id']}"
    assert req("GET", f"{base}/download", token).content == PDF
    assert req("GET", f"{base}/preview", token).status_code == 200
    assert req("GET", f"{base}/pages/1/image", token).status_code == 200

    # a team reply shows too, by name; the client's list of replies is in order
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", data={"body": "Thanks Dana"}
               ).status_code == 201
    shown = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token).json()["replies"]
    assert [(r["kind"], r["mine"]) for r in shown] == [("client", True), ("team", False)]

    # a general upload: a document tagged as the client's, never as the team's
    upload = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("gas_bill.pdf")])
    assert upload.status_code == 201, upload.text
    (item,) = upload.json()["items"]
    assert item["uploadedByClient"] is True and item["name"].endswith("gas_bill.pdf")
    assert set(item) == {"id", "name", "type", "size", "uploadedAt", "uploadedByClient"}
    docs = req("GET", f"{BASE}/{engagement}/documents", "a_member").json()["items"]
    assert [(d["document_id"], d["uploaded_by_client"], d["uploaded_by"]) for d in docs] == [
        (item["id"], True, DANA["email"])]

    # the audit trail: ids only
    for event, count in (("client_invited", 1), ("client_reply_added", 1), ("client_upload", 1)):
        assert audit_count(event) == count, event
    # every one belongs to the engagement, so the activity feed finds it
    assert rows("SELECT count(*) AS n FROM audit_logs WHERE event_type IN ('client_invited', 'client_reply_added', "
                "'client_upload') AND engagement_id = $1", uuid.UUID(engagement))[0]["n"] == 3
    events = rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type IN "
                  "('client_invited', 'client_reply_added', 'client_upload')")
    blob = " ".join(e["m"] for e in events)
    assert "Here is the bill" not in blob and "gas_bill" not in blob and DANA["email"] not in blob


def test_the_invite_is_idempotent_and_a_resend_replaces_the_link() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    assert req("POST", invite_url(engagement, contact)).status_code == 201
    first = token_from(DANA["email"])
    again = req("POST", invite_url(engagement, contact))
    assert again.status_code == 200 and again.json()["portal"]["status"] == "invited"
    assert len(INVITES) == 1  # nothing was sent the second time
    assert rows("SELECT count(*) AS n FROM users WHERE role = 'client'")[0]["n"] == 1
    assert rows("SELECT count(*) AS n FROM engagement_members WHERE access = 'client'")[0]["n"] == 1

    resent = req("POST", invite_url(engagement, contact, "invite/resend"))
    assert resent.status_code == 200 and len(INVITES) == 2
    second = token_from(DANA["email"])
    assert second != first
    old = req("POST", "/api/v1/auth/invite/accept", None, body={"token": first, "password": PASSWORD})
    assert old.status_code == 400  # the earlier link stopped working
    assert req("POST", "/api/v1/auth/invite/accept", None, body={"token": second, "password": PASSWORD}
               ).status_code == 200
    assert req("POST", invite_url(engagement, contact, "invite/resend")).status_code == 409
    assert req("POST", invite_url(engagement, contact, "invite/resend")).json() == {"detail": "already_accepted"}
    assert req("POST", invite_url(engagement, ids[SAM["email"]], "invite/resend")).json() == {
        "detail": "invite_not_found"}


def test_a_client_with_two_engagements_sees_both_and_not_another_orgs() -> None:
    first, ids1 = engagement_with_contacts()
    second, ids2 = engagement_with_contacts(contacts=[DANA], name="FY2025")
    other, _ = engagement_with_contacts("b_member", contacts=[{"name": "Zed", "email": "zed@other.test"}])
    for engagement in (first, second):
        raise_and_send(engagement, "ASK-1")
    raise_and_send(other, "ASK-1", token="b_member")
    token = invited_client(first, ids1[DANA["email"]])
    assert req("POST", invite_url(second, ids2[DANA["email"]])).status_code == 201  # same client user, no new email
    assert len(INVITES) >= 1 and rows("SELECT count(*) AS n FROM users WHERE role = 'client'")[0]["n"] == 1
    names = {i["name"] for i in req("GET", f"{PORTAL}/engagements", token).json()["items"]}
    assert names == {"FY2024 GHG verification", "FY2025"}
    for engagement in (first, second):
        assert portal_requests(engagement, token).status_code == 200
    # another org's engagement, an unknown id, a hostile id: 404, the same answer for each
    for hostile in (other, str(uuid.uuid4()), "x" * 3000, "..%2F..", "%E2%82%AC"):
        for tail in ("requests", "requests/ASK-1/thread"):
            response = req("GET", f"{PORTAL}/engagements/{hostile}/{tail}", token)
            assert response.status_code == 404, (hostile, tail)
            assert response.json()["detail"] in ("engagement_not_found", "Not Found"), (hostile, tail)  # %2F: no route
        assert req("POST", f"{PORTAL}/engagements/{hostile}/uploads", token, files=[pdf_file()]).status_code in (404, 415)
        assert req("POST", f"{PORTAL}/engagements/{hostile}/requests/ASK-1/replies", token,
                   data={"body": "x"}).status_code in (404, 415)


def test_a_client_is_on_only_the_engagements_they_were_invited_to() -> None:
    first, ids1 = engagement_with_contacts()
    second, _ = engagement_with_contacts(contacts=[DANA], name="FY2025")  # Dana is a contact there, never invited
    raise_and_send(first, "ASK-1")
    raise_and_send(second, "ASK-1")
    token = invited_client(first, ids1[DANA["email"]])
    assert [i["id"] for i in req("GET", f"{PORTAL}/engagements", token).json()["items"]] == [first]
    assert portal_requests(second, token).status_code == 404


def test_drafts_and_unknown_requests_are_invisible() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "SENT-1")
    raise_and_send(engagement, "DRAFT-1", send=False)
    token = invited_client(engagement, ids[DANA["email"]])
    assert [a["id"] for a in all_asks(portal_requests(engagement, token))] == ["SENT-1"]
    base = f"{PORTAL}/engagements/{engagement}/requests"
    for ask in ("DRAFT-1", "NOPE", "x" * 500):
        assert req("GET", f"{base}/{ask}/thread", token).json() == {"detail": "request_not_found"}, ask
        reply = req("POST", f"{base}/{ask}/replies", token, data={"body": "hi"})
        assert (reply.status_code, reply.json()) == (404, {"detail": "request_not_found"}), ask
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0


def test_comments_are_never_in_a_portal_response() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    marker = "INTERNAL-NOTE-ZEBRA-4417"
    made = req("POST", f"{BASE}/{engagement}/comments", "a_member",
               body={"target_type": "page", "target_key": "verification", "body": marker})
    assert made.status_code == 201, made.text
    token = invited_client(engagement, ids[DANA["email"]])
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "ok"})
    seen = [
        req("GET", f"{PORTAL}/engagements", token),
        portal_requests(engagement, token),
        req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token),
        reply,
    ]
    for response in seen:
        assert response.status_code in (200, 201) and marker not in response.text
        assert "comment" not in response.text.lower()
    # and the comment routes themselves are closed to the client
    assert req("GET", f"{BASE}/{engagement}/comments", token).status_code == 404


def test_an_internal_field_of_a_request_does_not_reach_the_client() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    resolved = req("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member",
                   body={"note": "INTERNAL-RESOLUTION-NOTE"})
    assert resolved.status_code == 200, resolved.text
    token = invited_client(engagement, ids[DANA["email"]])
    for response in (portal_requests(engagement, token),
                     req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token)):
        assert "INTERNAL-RESOLUTION-NOTE" not in response.text and "history" not in response.text
        assert "raisedBy" not in response.text and "member@acme.test" not in response.text
    assert all_asks(portal_requests(engagement, token))[0]["status"] == "closed"


# --- revoking, and who can be a client --------------------------------------------------------

def test_revoking_takes_effect_on_the_next_request_and_a_contact_can_be_invited_again() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    contact = ids[DANA["email"]]
    token = invited_client(engagement, contact)
    assert portal_requests(engagement, token).status_code == 200
    assert req("GET", f"{BASE}/{engagement}", "a_member").json()["settings"]["clientContacts"][0]["portal"][
        "status"] == "active"

    removed = req("DELETE", invite_url(engagement, contact, "access"))
    assert removed.status_code == 204
    # the live session, the very next request: refused. It was the client's last engagement, so the session ended too
    for url in (f"{PORTAL}/engagements/{engagement}/requests", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread"):
        assert req("GET", url, token).status_code in (401, 404)
    assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file()]).status_code in (401, 404)
    assert req("GET", "/api/v1/auth/me", token).status_code == 401
    assert rows("SELECT count(*) AS n FROM sessions WHERE user_id = (SELECT id FROM users WHERE email = $1)",
                DANA["email"])[0]["n"] == 0
    status = req("GET", f"{BASE}/{engagement}", "a_member").json()["settings"]["clientContacts"][0]["portal"]
    assert status["status"] == "revoked" and status["userId"] and status["invitedAt"]
    assert audit_count("client_access_revoked") == 1
    assert req("DELETE", invite_url(engagement, contact, "access")).status_code == 204  # already revoked: no-op
    assert audit_count("client_access_revoked") == 1
    assert req("DELETE", invite_url(engagement, ids[SAM["email"]], "access")).json() == {"detail": "no_portal_access"}

    # invited again: the same client user is given the engagement back (their password still works)
    again = req("POST", invite_url(engagement, contact))
    assert again.status_code == 201 and again.json()["portal"]["status"] == "active"
    assert rows("SELECT count(*) AS n FROM users WHERE role = 'client'")[0]["n"] == 1
    assert portal_requests(engagement, session_for(DANA["email"], "second-session")).status_code == 200


def test_removing_a_contact_from_setup_revokes_its_access_and_ends_the_sessions() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    token = invited_client(engagement, contact)
    assert portal_requests(engagement, token).status_code == 200
    patched = req("PATCH", f"{BASE}/{engagement}", "a_member", body={"settings": {"clientContacts": [SAM]}})
    assert patched.status_code == 200, patched.text
    assert portal_requests(engagement, token).status_code in (401, 404)
    assert req("GET", "/api/v1/auth/me", token).status_code == 401  # it was the client's last engagement
    assert rows("SELECT count(*) AS n FROM engagement_members WHERE access = 'client' AND removed_at IS NULL"
                )[0]["n"] == 0
    event = rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'client_access_revoked'")
    assert len(event) == 1 and json.loads(event[0]["m"])["reason"] == "contact_removed"
    # the id still revokes (already revoked: a no-op), and an unrelated save revokes nobody
    assert req("DELETE", invite_url(engagement, contact, "access")).status_code == 204
    assert req("PATCH", f"{BASE}/{engagement}", "a_member", body={"name": "Renamed"}).status_code == 200
    assert audit_count("client_access_revoked") == 1


def accept_invite_for(email: str) -> str:
    accepted = req("POST", "/api/v1/auth/invite/accept", None, body={"token": token_from(email), "password": PASSWORD})
    assert accepted.status_code == 200, accepted.text
    return session_for(email)


def test_changing_a_contacts_email_revokes_its_access_and_a_new_invite_goes_to_the_new_address() -> None:
    engagement, ids = engagement_with_contacts(contacts=[DANA])
    contact = ids[DANA["email"]]
    token = invited_client(engagement, contact)
    patched = req("PATCH", f"{BASE}/{engagement}", "a_member", body={"settings": {"clientContacts": [
        {"id": contact, "name": "Dana Reyes", "email": "dana.new@client.test"}]}})
    assert patched.status_code == 200, patched.text
    assert portal_requests(engagement, token).status_code in (401, 404)
    assert patched.json()["settings"]["clientContacts"][0]["portal"]["status"] == "revoked"
    event = rows("SELECT metadata::text AS m FROM audit_logs WHERE event_type = 'client_access_revoked'")
    assert json.loads(event[0]["m"])["reason"] == "contact_email_changed"
    again = req("POST", invite_url(engagement, contact))
    assert again.status_code == 201 and INVITES[-1][0] == "dana.new@client.test"
    new_token = accept_invite_for("dana.new@client.test")
    # a save that leaves the email alone (the name changes) keeps the access
    kept = req("PATCH", f"{BASE}/{engagement}", "a_member", body={"settings": {"clientContacts": [
        {"id": contact, "name": "Dana R.", "email": "dana.new@client.test"}]}})
    assert kept.status_code == 200 and portal_requests(engagement, new_token).status_code == 200
    assert audit_count("client_access_revoked") == 1


def test_revoking_one_engagement_is_a_404_on_the_next_request_while_the_session_lives_on() -> None:
    first, ids1 = engagement_with_contacts()
    second, ids2 = engagement_with_contacts(contacts=[DANA], name="FY2025")
    for engagement in (first, second):
        raise_and_send(engagement, "ASK-1")
    token = invited_client(first, ids1[DANA["email"]])
    assert req("POST", invite_url(second, ids2[DANA["email"]])).status_code == 201
    for engagement in (first, second):
        assert portal_requests(engagement, token).status_code == 200
    assert req("DELETE", invite_url(first, ids1[DANA["email"]], "access")).status_code == 204
    assert portal_requests(first, token).status_code == 404  # the very next request, same session
    assert req("GET", f"{PORTAL}/engagements/{first}/requests/ASK-1/thread", token).status_code == 404
    assert req("POST", f"{PORTAL}/engagements/{first}/requests/ASK-1/replies", token, data={"body": "x"}
               ).status_code == 404
    assert portal_requests(second, token).status_code == 200
    assert [i["id"] for i in req("GET", f"{PORTAL}/engagements", token).json()["items"]] == [second]


def test_a_team_users_email_cannot_become_a_client() -> None:
    engagement, ids = engagement_with_contacts(contacts=[
        {"name": "Mia Member", "email": "member@acme.test"}, {"name": "Ann Admin", "email": "admin@acme.test"}])
    for email in ("member@acme.test", "admin@acme.test"):
        response = req("POST", invite_url(engagement, ids[email]))
        assert (response.status_code, response.json()) == (409, {"detail": "email_is_team_user"}), email
    assert INVITES == []
    assert rows("SELECT count(*) AS n FROM users WHERE role = 'client'")[0]["n"] == 0
    assert rows("SELECT count(*) AS n FROM engagement_members WHERE access = 'client'")[0]["n"] == 0


def test_a_contact_without_an_email_cannot_be_invited() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    rows("UPDATE engagements SET settings = jsonb_set(settings, '{clientContacts,0,email}', '\"\"') WHERE id = $1",
         uuid.UUID(engagement))
    response = req("POST", invite_url(engagement, contact))
    assert (response.status_code, response.json()) == (422, {"detail": "contact_email_required"})
    assert req("POST", invite_url(engagement, "no-such-contact")).json() == {"detail": "contact_not_found"}
    assert INVITES == []


def test_who_may_invite() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    url = invite_url(engagement, contact)
    assert req("POST", url, None).status_code == 401
    assert req("POST", url, "provider").status_code == 403
    assert req("POST", url, "b_member").json() == {"detail": "engagement_not_found"}  # another org's
    # an org member who is not on the engagement
    other = engagement_with_contacts("a_admin")[0]
    assert req("POST", invite_url(other, contact), "a_member").status_code == 404
    assert req("POST", url, "a_admin").status_code == 201  # an org admin needs no membership
    assert rows("SELECT added_by FROM engagement_members WHERE access = 'client'")[0]["added_by"] == A_ADMIN


def test_an_archived_engagement_cannot_be_invited_to_but_can_be_revoked() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    token = invited_client(engagement, contact)
    raise_and_send(engagement, "ASK-1")
    assert req("PATCH", f"{BASE}/{engagement}", "a_member", body={"status": "archived"}).status_code == 200
    assert req("POST", invite_url(engagement, ids[SAM["email"]])).json() == {"detail": "engagement_archived"}
    reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "late"})
    assert (reply.status_code, reply.json()) == (409, {"detail": "engagement_archived"})
    assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file()]).status_code == 409
    assert portal_requests(engagement, token).status_code == 200  # reading still works
    assert req("DELETE", invite_url(engagement, contact, "access")).status_code == 204


def test_a_suspended_client_is_not_invited_again_and_cannot_sign_in() -> None:
    engagement, ids = engagement_with_contacts()
    contact = ids[DANA["email"]]
    token = invited_client(engagement, contact)
    rows("UPDATE users SET status = 'suspended' WHERE email = $1", DANA["email"])
    assert req("GET", "/api/v1/auth/me", token).status_code == 401
    response = req("POST", invite_url(engagement, ids[SAM["email"]]))
    assert response.status_code == 201  # Sam is another person
    rows("UPDATE engagement_members SET removed_at = now(), removed_by = $1 WHERE access = 'client'", A_MEMBER)
    refused = req("POST", invite_url(engagement, contact))
    assert (refused.status_code, refused.json()) == (409, {"detail": "client_suspended"})
    status = req("GET", f"{BASE}/{engagement}", "a_member").json()["settings"]["clientContacts"][0]["portal"]
    assert status["status"] == "revoked"


def test_the_team_people_lists_never_show_a_client() -> None:
    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    client_id = str(rows("SELECT id FROM users WHERE email = $1", DANA["email"])[0]["id"])
    members = req("GET", f"{BASE}/{engagement}/members", "a_member").json()["items"]
    assert [m["role"] for m in members] == ["org_member"]
    directory = req("GET", f"/api/v1/orgs/{ORG_A}/members", "a_member").json()["items"]
    assert DANA["email"] not in {m["email"] for m in directory}
    # a client cannot be made a team member, a task assignee or a promoted user
    assert req("POST", f"{BASE}/{engagement}/members", "a_member", body={"user_id": client_id}).status_code == 422
    assert req("DELETE", f"{BASE}/{engagement}/members/{client_id}", "a_member").status_code == 404
    assert rows("SELECT count(*) AS n FROM engagement_members WHERE access = 'client' AND removed_at IS NULL"
                )[0]["n"] == 1
    task = req("POST", f"/api/v1/orgs/{ORG_A}/tasks", "a_admin", body={"title": "x", "assignee_user_id": client_id})
    assert task.status_code in (404, 409, 422)
    promoted = req("PATCH", f"/api/v1/orgs/{ORG_A}/users/{client_id}", "a_admin", body={"role": "org_admin"})
    assert promoted.status_code == 409
    assert rows("SELECT role FROM users WHERE id = $1", uuid.UUID(client_id))[0]["role"] == "client"
    team = req("PATCH", f"{BASE}/{engagement}", "a_member", body={"settings": {"engagementTeam": [
        {"name": "Dana", "login": DANA["email"], "userId": client_id, "initials": "D"}]}})
    assert team.status_code == 422


# --- the central denial -------------------------------------------------------------------------

def test_a_team_user_and_a_provider_get_404_from_the_portal() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    for token in ("a_member", "a_admin", "provider", "b_member"):
        for url in (f"{PORTAL}/engagements", f"{PORTAL}/engagements/{engagement}/requests",
                    f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread"):
            assert req("GET", url, token).json() in ({"detail": "not_found"}, {"detail": "engagement_not_found"}), (
                token, url)  # the second: the guard's own answer for another org's member
        assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file()]).status_code == 404
    assert req("GET", f"{PORTAL}/engagements", None).status_code == 401


def test_every_route_of_the_app_is_a_404_for_a_real_client_session_unless_it_is_the_portals() -> None:
    """The route table, against Postgres, with a session a sign-in made: every route that is not one of the portal's,
    /auth/me or /auth/logout, or a public route that takes no session, answers 404 ``not_found`` (the role denial's
    code, used nowhere else) for a client. Every id in the URL is a real one of this engagement and org, so a 404
    cannot be a lookup that found nothing: the same URLs are shown to work for a team member."""

    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    reply = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", data={"body": "team"},
                files=[pdf_file()]).json()
    document = req("POST", f"{BASE}/{engagement}/documents/upload", "a_member", files=[pdf_file("team.pdf")],
                   file_field="file")
    assert document.status_code == 200, document.text
    real = {"org_id": str(ORG_A), "user_id": str(A_MEMBER), "engagement_id": engagement, "ask_id": "ASK-1",
            "contact_id": ids[DANA["email"]], "reply_id": reply["id"], "file_id": reply["files"][0]["id"],
            "document_id": document.json()["document_id"], "evidence_id": document.json()["evidence_id"]}
    application = create_app(Settings(environment="test", git_sha="t", ALLOWED_ORIGINS=ORIGIN))  # type: ignore[call-arg]
    seen = 0
    team_ok = 0
    for path, operations in application.openapi()["paths"].items():
        if _is_public(path) or path.startswith(("/api/v1/portal", "/v1/portal")) or path in (
                "/api/v1/auth/me", "/api/v1/auth/logout"):
            continue
        url = re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: real.get(m.group(1), "x"), path)
        for method in operations:
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            response = req(method.upper(), url, token, body={})
            seen += 1
            assert (response.status_code, response.json()) == (404, {"detail": "not_found"}), (
                method, path, response.status_code, response.text[:200])
            if method.upper() == "GET" and path.startswith("/api/v1/engagements/{engagement_id}") and (
                    path.count("{") == 1 or path.endswith(("/documents", "/members"))):
                assert req("GET", url, "a_member").status_code == 200, path  # the ids are real
                team_ok += 1
    assert seen > 150 and team_ok >= 3
    # the session survived every refusal (a refused route does not end it)
    assert req("GET", "/api/v1/auth/me", token).status_code == 200


def _is_public(path: str) -> bool:
    """The routes that take no session at all (sign-in, invite, password reset): a client uses them like anyone."""

    return bool(re.match(r"^/api/v1/auth/(login|login/verify|login/resend|invite/validate|invite/accept|"
                         r"password-reset/request|password-reset/confirm)$", path))


# --- hostile input ------------------------------------------------------------------------------

@pytest.fixture
def client_session() -> tuple[str, str, str]:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    return engagement, ids[DANA["email"]], invited_client(engagement, ids[DANA["email"]])


def test_hostile_uploads(client_session: tuple[str, str, str], uploads: Any) -> None:
    engagement, _contact, token = client_session
    url = f"{PORTAL}/engagements/{engagement}/uploads"

    def documents() -> int:
        return len(uploads.list_documents(engagement))

    program = ("run.pdf", b"MZ\x90\x00" + b"\x00" * 60, "application/pdf")  # a program named as a PDF
    for bad, expected in ((program, {415, 422}), (("empty.pdf", b"", "application/pdf"), {415, 422}),
                          (("notes.exe", b"data", "application/octet-stream"), {415, 422}),
                          (("archive.zip", b"PK\x03\x04" + b"\x00" * 30, "application/zip"), {415, 422}),
                          (("script.sh", b"#!/bin/sh\nrm -rf /\n", "text/plain"), {415, 422})):
        response = req("POST", url, token, files=[bad])
        assert response.status_code in expected and isinstance(response.json()["detail"], str), (bad[0], response.text)
    assert documents() == 0
    assert req("POST", url, token, files=[]).json() == {"detail": "no_files"}
    assert req("POST", url, token, data={"x": "y"}).json() == {"detail": "no_files"}
    assert req("POST", url, token, files=[pdf_file(f"f{i}.pdf") for i in range(11)]).json() == {
        "detail": "too_many_files"}
    assert req("POST", url, token, files=[pdf_file()], data={"client_upload_id": "not-a-uuid"}).json() == {
        "detail": "invalid_client_upload_id"}
    # one bad file refuses the whole upload: nothing of it is kept
    assert req("POST", url, token, files=[pdf_file("ok.pdf"), program]).status_code in (415, 422)
    assert documents() == 0
    # the client cannot tag, name the uploader or choose the role: those are not inputs
    sneaky = req("POST", url, token, files=[pdf_file("a.pdf")], data={
        "uploaded_by_client": "false", "uploaded_by": "ceo@acme.test", "document_role": "approved"})
    assert sneaky.status_code == 201
    (document,) = uploads.list_documents(engagement)
    assert (document["uploaded_by_client"], document["uploaded_by"], document["document_role"]) == (
        True, DANA["email"], "source_evidence")
    # odd names are cleaned, never trusted
    for name in ("../../etc/passwd.pdf", "résumé_账单 🙂.pdf", "a" * 400 + ".pdf", "bi‮di.pdf"):
        made = req("POST", url, token, files=[pdf_file(name)])
        assert made.status_code in (201, 422), (name, made.text)
        if made.status_code == 201:
            shown = made.json()["items"][0]["name"]
            assert "/" not in shown and "\\" not in shown and len(shown) <= 200 + 40
    # the same upload id is the same upload
    uid = str(uuid.uuid4())
    one = req("POST", url, token, files=[pdf_file("twice.pdf")], data={"client_upload_id": uid}).json()
    two = req("POST", url, token, files=[pdf_file("twice.pdf")], data={"client_upload_id": uid}).json()
    assert one["items"][0]["id"] == two["items"][0]["id"]


def test_hostile_replies(client_session: tuple[str, str, str]) -> None:
    engagement, _contact, token = client_session
    url = f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies"
    assert req("POST", url, token, data={"body": ""}).json() == {"detail": "empty_reply"}
    assert req("POST", url, token, data={"body": "   \n  "}).json() == {"detail": "empty_reply"}
    assert req("POST", url, token, data={"body": "x" * 10001}).json() == {"detail": "invalid_body"}
    assert req("POST", url, token, data={"body": "a\x00b"}).json() == {"detail": "invalid_body"}
    assert req("POST", url, token, data={"body": "ok"}, files=[pdf_file(f"f{i}.pdf") for i in range(11)]).json() == {
        "detail": "too_many_files"}
    program = ("run.pdf", b"MZ\x90\x00" + b"\x00" * 60, "application/pdf")
    assert req("POST", url, token, data={"body": "ok"}, files=[program]).status_code in (415, 422)
    assert req("POST", url, token, data={"body": "ok"}, headers={"Idempotency-Key": "bad key!"}).json() == {
        "detail": "invalid_idempotency_key"}
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0
    unicode_body = "Zażółć gęślą jaźń 账单 🙂 <script>alert(1)</script>"
    made = req("POST", url, token, data={"body": unicode_body}, headers={"Idempotency-Key": "k-1"})
    assert made.status_code == 201 and made.json()["body"] == unicode_body
    again = req("POST", url, token, data={"body": unicode_body}, headers={"Idempotency-Key": "k-1"})
    assert again.status_code == 200 and again.json()["id"] == made.json()["id"]  # a double submit
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 1
    assert audit_count("client_reply_added") == 1  # the double submit is not a second event
    # a reply cannot claim another author, kind or request
    sneaky = req("POST", url, token, data={"body": "hi", "author_kind": "team", "author_name": "Mia Member"})
    assert sneaky.status_code == 201
    stored = rows("SELECT author_kind, author_name FROM request_replies ORDER BY created_at DESC LIMIT 1")[0]
    assert (stored["author_kind"], stored["author_name"]) == ("client", "Dana Reyes")
    # another request's file is not served through this one
    file_id = req("POST", url, token, data={"body": "f"}, files=[pdf_file()]).json()
    other = (f"{PORTAL}/engagements/{engagement}/requests/NOPE/replies/{file_id['id']}/files/"
             f"{file_id['files'][0]['id']}/download")
    assert req("GET", other, token).status_code == 404


def test_a_client_cannot_delete_or_change_anything_of_the_teams() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    reply = req("POST", f"{BASE}/{engagement}/requests/ASK-1/replies", "a_member", data={"body": "team note"}).json()
    for method, url in (("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{reply['id']}"),
                        ("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve"),
                        ("POST", f"{BASE}/{engagement}/requests/ASK-1/withdraw"),
                        ("PATCH", f"{BASE}/{engagement}/requests/ASK-1"),
                        ("POST", f"{BASE}/{engagement}/requests"),
                        ("PATCH", f"{BASE}/{engagement}"),
                        ("GET", f"{BASE}/{engagement}"),
                        ("GET", f"{BASE}"),
                        ("DELETE", invite_url(engagement, ids[SAM["email"]], "access")),
                        ("POST", invite_url(engagement, ids[SAM["email"]]))):
        assert req(method, url, token, body={}).status_code == 404, (method, url)
    assert req("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "a_member").json()["replies"][0]["deleted"] is False


def test_the_password_hash_helper_is_the_one_the_invite_flow_uses() -> None:
    """Sign-in of an invited client uses the ordinary password check: a wrong password is refused like anyone's."""

    engagement, ids = engagement_with_contacts()
    invited_client(engagement, ids[DANA["email"]])
    bad = req("POST", "/api/v1/auth/login", None, body={"email": DANA["email"], "password": "wrong wrong wrong",
                                                       "org_slug": "acme"})
    assert bad.status_code in (400, 401)
    assert hash_password(PASSWORD) != hash_password(PASSWORD)  # salted: nothing here is a fixed value
    assert json.dumps(OTPS) == "[]"  # no code was sent for the failed attempt
    assert documents_api.current_upload_service() is not None


# --- a retried general upload ---------------------------------------------------------------------

@pytest.fixture(params=["memory", "postgres"])
def stored(request: Any, uploads: Any) -> Any:
    """Both document repositories: returns ``documents(engagement)``, the stored records, and the storage."""

    if request.param == "memory":
        yield uploads.list_documents, uploads.storage_service
        return
    rows("TRUNCATE s1_documents")
    service = DocumentUploadService(storage_service=uploads.storage_service,
                                    document_repository=PostgresDocumentRepository())
    documents_api.configure_services(upload_service=service)  # `uploads` puts the originals back
    yield (lambda engagement: [json.loads(r["record"]) for r in rows(
        "SELECT record FROM s1_documents WHERE engagement_id = $1 ORDER BY seq", engagement)],
        uploads.storage_service)


def _upload_once(engagement: str, token: str, upload_id: str) -> Any:
    return req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("bill.pdf")],
               data={"client_upload_id": upload_id})


def _client_with_upload_id() -> tuple[str, str, str]:
    engagement, ids = engagement_with_contacts()
    return engagement, invited_client(engagement, ids[DANA["email"]]), str(uuid.uuid4())


def _assert_filed_once(engagement: str, stored: Any, response: Any) -> None:
    documents, storage = stored
    assert response.status_code == 201, response.text
    document_id = response.json()["items"][0]["id"]
    document = next(d for d in documents(engagement) if d["document_id"] == document_id)
    assert document["processing_status"] != "failed" and not document.get("exact_duplicate_of")
    assert storage.exists(document["storage_uri"])
    assert len(rows("SELECT 1 FROM workpaper_items WHERE kind = 'document' AND item_key = $1", document_id)) == 1
    assert audit_count("client_upload") == 1


def test_a_retry_after_filing_failed_stores_and_files_the_file(stored: Any, monkeypatch: Any) -> None:
    engagement, token, upload_id = _client_with_upload_id()
    real = portal.file_in_client_inbox

    async def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(portal, "file_in_client_inbox", boom)
    assert _upload_once(engagement, token, upload_id).status_code == 503
    monkeypatch.setattr(portal, "file_in_client_inbox", real)
    _assert_filed_once(engagement, stored, _upload_once(engagement, token, upload_id))
    assert _upload_once(engagement, token, upload_id).status_code == 201  # and now it is a plain repeat
    assert audit_count("client_upload") == 1
    assert len([d for d in stored[0](engagement) if not d.get("exact_duplicate_of")]) == 1  # one file counts


def test_a_retry_files_what_was_stored_when_the_server_stopped_before_filing(stored: Any, monkeypatch: Any) -> None:
    engagement, token, upload_id = _client_with_upload_id()
    real = portal.file_in_client_inbox

    class Stopped(BaseException):
        pass

    async def stop(*args: Any, **kwargs: Any) -> None:
        raise Stopped  # nothing catches it, so nothing cleans up: as if the process died here

    monkeypatch.setattr(portal, "file_in_client_inbox", stop)
    with pytest.raises(BaseException):  # noqa: B017, PT011 - however the transport reports the stop
        _upload_once(engagement, token, upload_id)
    monkeypatch.setattr(portal, "file_in_client_inbox", real)
    assert len(stored[0](engagement)) == 1 and audit_count("client_upload") == 0
    _assert_filed_once(engagement, stored, _upload_once(engagement, token, upload_id))
    assert len(stored[0](engagement)) == 1


def test_two_retries_at_the_same_moment_make_one_upload(stored: Any) -> None:
    engagement, token, upload_id = _client_with_upload_id()

    async def both() -> list[Any]:
        send = lambda: _send("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,  # noqa: E731
                             files=[pdf_file("bill.pdf")], data={"client_upload_id": upload_id})
        return await asyncio.gather(send(), send())

    one, two = asyncio.run(both())
    assert one.json() == two.json()
    _assert_filed_once(engagement, stored, two)
    assert len(stored[0](engagement)) == 1
