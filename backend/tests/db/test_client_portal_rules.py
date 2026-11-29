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
