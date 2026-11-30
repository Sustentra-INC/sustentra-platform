# ruff: noqa: F811
"""BE-8, second part: what a client may see of a request (sent, never a draft), the withdrawn rule, the client cap,
the "Uploaded by client" folder, and the upload failure / replay / rate rules.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.tests.db.test_client_portal import (  # noqa: F401 - fixtures are autouse
    BASE,
    DANA,
    INVITES,
    PORTAL,
    SAM,
    all_asks,
    audit_count,
    clear_mail,
    engagement_with_contacts,
    invite_url,
    invited_client,
    pdf_file,
    portal_requests,
    pytestmark,
    raise_and_send,
    req,
    rows,
    seeded,
    uploads,
)
from backend.tests.db.test_engagements import ORG_A


def withdraw(engagement: str, ask: str, token: str = "a_member") -> None:
    response = req("POST", f"{BASE}/{engagement}/requests/{ask}/withdraw", token, body={"reason": "not needed"})
    assert response.status_code == 200, response.text


# --- sent, not state -----------------------------------------------------------------------------

def test_a_draft_withdrawn_before_it_was_sent_is_invisible_everywhere() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "SENT-1")
    raise_and_send(engagement, "DRAFT-1", send=False)
    withdraw(engagement, "DRAFT-1")
    token = invited_client(engagement, ids[DANA["email"]])
    assert [a["id"] for a in all_asks(portal_requests(engagement, token))] == ["SENT-1"]
    base = f"{PORTAL}/engagements/{engagement}/requests/DRAFT-1"
    assert req("GET", f"{base}/thread", token).json() == {"detail": "request_not_found"}
    reply = req("POST", f"{base}/replies", token, data={"body": "hi"})
    assert (reply.status_code, reply.json()) == (404, {"detail": "request_not_found"})
    # a file of that request cannot be reached either (made through the team's route: no reply can exist on a draft,
    # so the ids are the shape of real ones)
    files = f"{base}/replies/{uuid.uuid4()}/files/{uuid.uuid4()}"
    for tail in ("download", "preview", "pages/1/image"):
        assert req("GET", f"{files}/{tail}", token).json() == {"detail": "request_not_found"}, tail
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 0


def test_a_request_sent_and_then_withdrawn_is_shown_as_closed_and_takes_no_reply() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    first = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "one"},
                files=[pdf_file()]).json()
    withdraw(engagement, "ASK-1")
    (ask,) = all_asks(portal_requests(engagement, token))
    assert ask["id"] == "ASK-1" and ask["status"] == "closed"
    assert "withdraw" not in portal_requests(engagement, token).text.lower()  # the reason never reaches the client
    thread = req("GET", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/thread", token)
    assert thread.status_code == 200 and [r["body"] for r in thread.json()["replies"]] == ["one"]
    refused = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "two"})
    assert (refused.status_code, refused.json()) == (409, {"detail": "request_withdrawn"})
    assert rows("SELECT count(*) AS n FROM request_replies")[0]["n"] == 1
    # its earlier files are still served
    url = (f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies/{first['id']}/files/{first['files'][0]['id']}")
    assert req("GET", f"{url}/download", token).status_code == 200


def test_a_resolved_request_still_takes_a_reply() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    assert req("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member", body={}).status_code == 200
    assert all_asks(portal_requests(engagement, token))[0]["status"] == "closed"
    made = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "one more"})
    assert made.status_code == 201, made.text


# --- seats and the client cap ----------------------------------------------------------------------

def test_clients_take_no_team_seat_and_have_their_own_cap() -> None:
    engagement, ids = engagement_with_contacts()
    # the org has 2 team users: with 3 seats, one invited client must not use the last one
    rows("UPDATE organizations SET max_users = 3 WHERE id = $1", ORG_A)
    assert req("POST", invite_url(engagement, ids[DANA["email"]])).status_code == 201
    team = req("POST", f"/api/v1/orgs/{ORG_A}/invites", "a_admin", body={
        "email": "new.teammate@acme.test", "role": "org_member", "first_name": "New", "last_name": "Mate"})
    assert team.status_code == 201, team.text  # the client did not take the seat
    listed = req("GET", f"/api/v1/orgs/{ORG_A}/users", "a_admin").json()
    assert listed["seats_used"] == 3 and listed["max_users"] == 3  # 2 team + the new teammate; the client is not counted
    # a full org still invites a client (no seat), until the client cap
    assert req("POST", invite_url(engagement, ids[SAM["email"]])).status_code == 201
    rows("INSERT INTO users (org_id, email, role, status) SELECT $1, 'c' || g || '@filler.test', 'client', 'active' "
         "FROM generate_series(1, 197) g", ORG_A)
    assert rows("SELECT count(*) AS n FROM users WHERE role = 'client' AND status IN ('invited', 'active')"
                )[0]["n"] == 199
    extra, ids2 = engagement_with_contacts(contacts=[{"name": "One More", "email": "one@client.test"},
                                                     {"name": "Over", "email": "over@client.test"}], name="FY2025")
    assert req("POST", invite_url(extra, ids2["one@client.test"])).status_code == 201  # the 200th
    over = req("POST", invite_url(extra, ids2["over@client.test"]))
    assert (over.status_code, over.json()) == (422, {"detail": "client_limit_reached"})
    # an existing client given another engagement is not a new user: not capped
    assert req("POST", invite_url(extra, ids2["one@client.test"])).status_code == 200


# --- "Uploaded by client" --------------------------------------------------------------------------

def tree(engagement: str) -> dict[str, Any]:
    response = req("GET", f"/api/v1/engagements/{engagement}/evidence-tree", "a_member")
    assert response.status_code == 200, response.text
    return response.json()["blocks"]["supporting"]


def test_portal_uploads_are_filed_in_the_uploaded_by_client_folder_until_moved() -> None:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    assert tree(engagement)["client_uploads"] == {
        "key": "supporting:client_uploads", "label": "Uploaded by client", "kind": "client_uploads",
        "feedsCalculation": False, "counts": tree(engagement)["client_uploads"]["counts"],
        "pendingFromRequests": 0, "documents": [], "supersededDocuments": []}
    made = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("bill.pdf")])
    assert made.status_code == 201, made.text
    document_id = made.json()["items"][0]["id"]
    node = tree(engagement)["client_uploads"]
    assert [d["document_id"] for d in node["documents"]] == [document_id]
    assert node["documents"][0]["uploaded_by_client"] is True and node["feedsCalculation"] is False
    assert tree(engagement)["unassigned"] == [] and node["counts"]["documents"] == 1
    # a team document does not go there
    team = req("POST", f"{BASE}/{engagement}/documents/upload", "a_member", files=[pdf_file("team.pdf")],
               file_field="file")
    assert team.status_code == 200
    assert [d["document_id"] for d in tree(engagement)["client_uploads"]["documents"]] == [document_id]
    # the reviewer moves it out (to General) and back
    moved = req("POST", f"{BASE}/{engagement}/documents/{document_id}/placements", "a_member", body={
        "from": "supporting:client_uploads", "to": "stationary:general"})
    assert moved.status_code == 200, moved.text
    assert tree(engagement)["client_uploads"]["documents"] == []
    back = req("POST", f"{BASE}/{engagement}/documents/{document_id}/placements", "a_member", body={
        "from": "stationary:general", "to": "supporting:client_uploads"})
    assert back.status_code == 200, back.text
    assert [d["document_id"] for d in tree(engagement)["client_uploads"]["documents"]] == [document_id]


# --- upload failure, replay, rate -------------------------------------------------------------------

def test_a_storage_failure_mid_upload_undoes_the_files_and_answers_503(uploads: Any,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    real = uploads.upload_document
    calls = {"n": 0}

    def flaky(**kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(**kwargs)

    monkeypatch.setattr(uploads, "upload_document", flaky)
    response = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
                   files=[pdf_file("a.pdf"), pdf_file("b.pdf"), pdf_file("c.pdf")])
    assert (response.status_code, response.json()) == (503, {"detail": "upload_failed"})
    stored = uploads.list_documents(engagement)
    assert len(stored) == 2 and {d["processing_status"] for d in stored} == {"failed"}  # undone: marked, bytes removed
    for document in stored:
        assert not documents_api.current_upload_service().storage_service.resolve_storage_uri(
            document["storage_uri"]).exists()
    assert audit_count("client_upload") == 0
    assert rows("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'document'")[0]["n"] == 0
    monkeypatch.setattr(uploads, "upload_document", real)
    assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("d.pdf")]
               ).status_code == 201  # the next upload is fine


def test_a_replayed_upload_id_writes_no_second_event_or_placement() -> None:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    uid = str(uuid.uuid4())
    url = f"{PORTAL}/engagements/{engagement}/uploads"
    one = req("POST", url, token, files=[pdf_file("twice.pdf")], data={"client_upload_id": uid})
    two = req("POST", url, token, files=[pdf_file("twice.pdf")], data={"client_upload_id": uid})
    assert one.status_code == two.status_code == 201
    assert one.json()["items"][0]["id"] == two.json()["items"][0]["id"]
    assert audit_count("client_upload") == 1
    assert rows("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'document'")[0]["n"] == 1


def test_a_client_may_upload_50_files_an_hour() -> None:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    url = f"{PORTAL}/engagements/{engagement}/uploads"
    for batch in range(5):
        made = req("POST", url, token, files=[pdf_file(f"f{batch}-{i}.pdf") for i in range(10)])
        assert made.status_code == 201, made.text
    refused = req("POST", url, token, files=[pdf_file("one-more.pdf")])
    assert (refused.status_code, refused.json()) == (429, {"detail": "too_many_uploads"})
    assert 1 <= int(refused.headers["Retry-After"]) <= 3600
    assert len(rows("SELECT 1 FROM workpaper_items WHERE kind = 'document'")) == 50
    # another client of the same org is not held back by it
    other = invited_client(engagement, ids[SAM["email"]], SAM["email"])
    assert req("POST", url, other, files=[pdf_file("sam.pdf")]).status_code == 201
    assert INVITES  # (mail was captured, not sent)


# --- review round 2 ----------------------------------------------------------------------------------

def reply_with(engagement: str, token: str, count: int, name: str = "r") -> Any:
    return req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "here"},
               files=[pdf_file(f"{name}{i}.pdf") for i in range(count)])


def test_reply_files_share_the_50_an_hour_budget_with_uploads() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    for batch in range(3):
        assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
                   files=[pdf_file(f"u{batch}-{i}.pdf") for i in range(10)]).status_code == 201
    for batch in range(2):
        assert reply_with(engagement, token, 10, f"b{batch}-").status_code == 201
    refused = reply_with(engagement, token, 1, "over")
    assert (refused.status_code, refused.json()) == (429, {"detail": "too_many_uploads"})
    assert 1 <= int(refused.headers["Retry-After"]) <= 3600
    again = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("late.pdf")])
    assert (again.status_code, again.json()) == (429, {"detail": "too_many_uploads"})
    assert req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token,
               data={"body": "text only"}).status_code == 201  # no files, no budget used


def test_two_concurrent_replies_cannot_both_pass_the_budget() -> None:
    from concurrent.futures import ThreadPoolExecutor

    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    for batch in range(4):
        assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
                   files=[pdf_file(f"u{batch}-{i}.pdf") for i in range(10)]).status_code == 201
    with ThreadPoolExecutor(2) as pool:  # 40 used: two replies of 6 files, only one fits
        codes = sorted(f.result().status_code for f in [pool.submit(reply_with, engagement, token, 6, f"c{n}-")
                                                        for n in range(2)])
    assert codes == [201, 429]


def test_a_team_user_of_another_org_cannot_become_a_client_and_a_client_cannot_become_a_team_user() -> None:
    engagement, ids = engagement_with_contacts(contacts=[
        {"name": "Beta Member", "email": "member@beta.test"}, {"name": "Ops", "email": "ops@sustentra.test"},
        DANA])
    for email in ("member@beta.test", "ops@sustentra.test"):
        response = req("POST", invite_url(engagement, ids[email]))
        assert (response.status_code, response.json()) == (409, {"detail": "email_is_team_user"}), email
    assert rows("SELECT count(*) AS n FROM users WHERE role = 'client'")[0]["n"] == 0
    assert INVITES == []
    # the scope was put back: the same request keeps working as the org's user
    assert req("POST", invite_url(engagement, ids[DANA["email"]])).status_code == 201
    # a client of org A cannot be invited as a team user of org A (same org: the older check) ...
    # ... and a client of ANOTHER org cannot either
    rows("INSERT INTO users (org_id, email, role, status) VALUES ($1, 'cross@client.test', 'client', 'active')",
         uuid.UUID("bbbbbbbb-0000-0000-0000-0000000000e1"))
    team = req("POST", f"/api/v1/orgs/{ORG_A}/invites", "a_admin", body={
        "email": "cross@client.test", "role": "org_member", "first_name": "X", "last_name": "Y"})
    assert team.status_code == 409, team.text
    assert team.json() == {"detail": "email_is_client_user"}


def test_reactivating_a_suspended_client_counts_toward_the_cap() -> None:
    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])
    assert token
    client_id = str(rows("SELECT id FROM users WHERE email = $1", DANA["email"])[0]["id"])
    assert req("POST", f"/api/v1/orgs/{ORG_A}/users/{client_id}/suspend", "a_admin").status_code == 200
    rows("INSERT INTO users (org_id, email, role, status) SELECT $1, 'c' || g || '@filler.test', 'client', 'active' "
         "FROM generate_series(1, 200) g", ORG_A)
    full = req("POST", f"/api/v1/orgs/{ORG_A}/users/{client_id}/reactivate", "a_admin")
    assert (full.status_code, full.json()) == (422, {"detail": "client_limit_reached"})
    rows("UPDATE users SET status = 'suspended' WHERE email = 'c1@filler.test'")
    assert req("POST", f"/api/v1/orgs/{ORG_A}/users/{client_id}/reactivate", "a_admin").status_code == 200


def test_a_failure_after_the_files_are_stored_leaves_no_unfiled_document(
        uploads: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import client_portal_service as portal

    engagement, ids = engagement_with_contacts()
    token = invited_client(engagement, ids[DANA["email"]])

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(portal, "record_client_event", broken)
    response = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
                   files=[pdf_file("a.pdf"), pdf_file("b.pdf")])
    assert (response.status_code, response.json()) == (503, {"detail": "upload_failed"})
    stored = uploads.list_documents(engagement)
    assert all(d["processing_status"] == "failed" for d in stored)  # marked, never left to be read
    assert audit_count("client_upload") == 0
    assert rows("SELECT count(*) AS n FROM workpaper_items WHERE kind = 'document'")[0]["n"] == 0


def test_macro_enabled_office_files_are_refused_from_a_client() -> None:
    import io
    import zipfile

    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("[Content_Types].xml", "<x/>")
        package.writestr("xl/vbaProject.bin", b"macro")
    macro = buffer.getvalue()
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    for name in ("book.xlsm", "book.XLSB", "doc.docm", "deck.pptm", "disguised.xlsx"):
        bad = req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[(name, macro, xlsx)])
        assert (bad.status_code, bad.json()) == (415, {"detail": "unsupported_type"}), name
        reply = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token,
                    data={"body": "x"}, files=[(name, macro, xlsx)])
        assert (reply.status_code, reply.json()) == (415, {"detail": "unsupported_type"}), name
    assert audit_count("client_upload") == 0 and audit_count("client_reply_added") == 0
    assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token, files=[pdf_file("ok.pdf")]
               ).status_code == 201


def test_the_team_engagement_list_ignores_a_client_membership_row_and_unknown_roles_see_nothing() -> None:
    engagement, ids = engagement_with_contacts()
    from backend.tests.db.test_engagements import A_MEMBER

    # a stray client-access row on a team user must not make the engagement visible to them
    rows("DELETE FROM engagement_members WHERE user_id = $1", A_MEMBER)
    assert req("GET", "/api/v1/engagements", "a_member").json()["items"] == []
    rows("INSERT INTO engagement_members (org_id, engagement_id, user_id, access) VALUES ($1, $2, $3, 'client')",
         ORG_A, uuid.UUID(engagement), A_MEMBER)
    assert req("GET", "/api/v1/engagements", "a_member").json()["items"] == []
    assert [e["id"] for e in req("GET", "/api/v1/engagements", "a_admin").json()["items"]] == [engagement]


def test_a_replayed_reply_at_the_limit_returns_the_first_reply_and_uses_no_budget() -> None:
    engagement, ids = engagement_with_contacts()
    raise_and_send(engagement, "ASK-1")
    token = invited_client(engagement, ids[DANA["email"]])
    url = f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies"
    key = {"Idempotency-Key": str(uuid.uuid4())}
    first = req("POST", url, token, data={"body": "here"}, files=[pdf_file("one.pdf")], headers=key)
    assert first.status_code == 201, first.text
    for batch in range(4):
        assert req("POST", f"{PORTAL}/engagements/{engagement}/uploads", token,
                   files=[pdf_file(f"u{batch}-{i}.pdf") for i in range(10)]).status_code == 201
    assert reply_with(engagement, token, 9, "fill").status_code == 201  # 1 + 40 + 9 = 50: the budget is spent
    assert reply_with(engagement, token, 1, "over").status_code == 429
    again = req("POST", url, token, data={"body": "here"}, files=[pdf_file("one.pdf")], headers=key)
    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])  # not a 429
    assert audit_count("client_reply_added") == 2  # the replay wrote nothing and counted nothing
    other = req("POST", f"{PORTAL}/engagements/{engagement}/requests/ASK-1/replies", token, data={"body": "x"},
                files=[pdf_file("two.pdf")], headers={"Idempotency-Key": str(uuid.uuid4())})
    assert other.status_code == 429  # a new key still meets the limit
