# ruff: noqa: F811
"""BE-6: request threads, replies with files, statuses, through the real app and Postgres RLS.

Files go through a temp-dir byte store (the one documents use). Org and engagement isolation, hostile input, the
double submit, the tombstone, serving and the counts in the tree are covered.

Needs TEST_DATABASE_URL (owner, for seeding) and TEST_APP_DATABASE_URL (app_user).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from backend.app.api import documents as documents_api
from backend.app.repositories.document_repository import InMemoryDocumentRepository
from backend.app.services.document_upload_service import DocumentUploadService
from backend.app.services.local_storage_service import LocalStorageService
from backend.app.core.security_primitives import hash_token
from backend.app.services.sessions import SESSION_COOKIE
from backend.tests.db.test_engagements import (  # noqa: F401 - `seeded` is an autouse fixture
    A_MEMBER,
    APP_URL,
    BASE,
    ORG_A as A_ORG,
    ORIGIN,
    _admin,
    _app,
    call,
    create,
    db,
    httpx,
    pytestmark,
    seeded,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
MAX = 25 * 1024 * 1024


def make_pdf(pages: int = 2) -> bytes:
    import fitz

    pdf = fitz.open()
    for number in range(pages):
        pdf.new_page().insert_text((72, 72), f"Page {number + 1}")
    data = pdf.tobytes()
    pdf.close()
    return bytes(data)


PDF = make_pdf(2)


@pytest.fixture(autouse=True)
def uploads(tmp_path: Any) -> Any:
    original = (documents_api._upload_service, documents_api._pipeline_service, documents_api._storage_service)
    service = DocumentUploadService(storage_service=LocalStorageService(tmp_path / "uploads"),
                                    document_repository=InMemoryDocumentRepository())
    documents_api.configure_services(upload_service=service)
    yield service
    documents_api.configure_services(upload_service=original[0], pipeline_service=original[1],
                                     storage_service=original[2])


async def _multipart(method: str, path: str, token: str | None, data: dict[str, str] | None,
                     files: list[tuple[str, bytes, str]] | None, headers: dict[str, str] | None) -> Any:
    engine = db.create_engine(APP_URL or "", pool_size=2, max_overflow=0)
    try:
        transport = httpx.ASGITransport(app=_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
            # Always multipart (what a browser's FormData sends), even with no file: a text field is a part too.
            parts: list[Any] = [(name, (None, value)) for name, value in (data or {}).items()]
            parts += [("files", f) for f in files or []]
            return await client.request(
                method, path, cookies={SESSION_COOKIE: token} if token else None,
                files=parts or [("note", (None, ""))], headers={"Origin": ORIGIN, **(headers or {})})
    finally:
        await engine.dispose()


def post_reply(engagement_id: str, ask_id: str = "ASK-1", body: str | None = "Portal copy attached.",
               files: list[tuple[str, bytes, str]] | None = None, token: str = "a_member",
               key: str | None = None) -> Any:
    data = {} if body is None else {"body": body}
    headers = {"Idempotency-Key": key} if key else None
    return asyncio.run(_multipart("POST", f"{BASE}/{engagement_id}/requests/{ask_id}/replies", token, data, files,
                                  headers))


def pdf_file(name: str = "modesto_gas_aug_2025.pdf", data: bytes = PDF) -> tuple[str, bytes, str]:
    return (name, data, "application/pdf")


def raise_and_send(engagement_id: str, ask_id: str = "ASK-1", token: str = "a_member", send: bool = True,
                   category: str | None = None) -> None:
    body: dict[str, Any] = {"id": ask_id, "type": "clarify", "whatIsNeeded": "Please explain the August gap",
                            "source": {"origin": "requests_tab", "itemLabel": "August gap"}}
    if category:
        body["category"] = category
    made = call("POST", f"{BASE}/{engagement_id}/requests", token, body)
    assert made.status_code == 201, made.text
    if send:
        sent = call("POST", f"{BASE}/{engagement_id}/requests/send", token, {"askIds": [ask_id]})
        assert sent.status_code == 200, sent.text


def engagement_with_request(token: str = "a_member", ask_id: str = "ASK-1") -> str:
    engagement = create(token)["id"]
    raise_and_send(engagement, ask_id, token)
    return engagement


def thread(engagement_id: str, ask_id: str = "ASK-1", token: str = "a_member") -> Any:
    return call("GET", f"{BASE}/{engagement_id}/requests/{ask_id}/thread", token)


def file_url(engagement_id: str, reply: dict[str, Any], index: int = 0, tail: str = "download",
             ask_id: str = "ASK-1") -> str:
    return (f"{BASE}/{engagement_id}/requests/{ask_id}/replies/{reply['id']}/files/"
            f"{reply['files'][index]['id']}/{tail}")


def audit(event: str) -> list[Any]:
    return asyncio.run(_admin("SELECT actor_user_id, target_id, metadata::text AS metadata FROM audit_logs "
                              "WHERE event_type = $1 ORDER BY created_at, id", event))


def reply_ok(engagement_id: str, **kw: Any) -> dict[str, Any]:
    response = post_reply(engagement_id, **kw)
    assert response.status_code == 201, response.text
    return response.json()


A_MEMBER_2 = uuid.UUID("aaaaaaaa-4444-0000-0000-0000000000e1")


@pytest.fixture(autouse=True)
def second_member(seeded: None) -> None:
    """A second org-A member (not an admin), with a session, who is on no engagement unless a test adds them."""

    async def seed() -> None:
        await _admin("INSERT INTO users (id, org_id, email, role) VALUES ($1, $2, 'two@acme.test', 'org_member')",
                     A_MEMBER_2, A_ORG)
        now = datetime.now(UTC)
        await _admin("INSERT INTO sessions (user_id, org_id, token_hash, created_at, expires_at, last_seen_at) "
                     "VALUES ($1, $2, $3, $4, $5, $4)", A_MEMBER_2, A_ORG, hash_token("a_member_2"), now,
                     now + timedelta(days=1))

    asyncio.run(seed())


def add_member(engagement_id: str, user_id: uuid.UUID = A_MEMBER_2) -> None:
    asyncio.run(_admin("INSERT INTO engagement_members (org_id, engagement_id, user_id) VALUES ($1, $2, $3)",
                       A_ORG, uuid.UUID(engagement_id), user_id))


# --- a request from the Requests tab ------------------------------------------------------------

def test_a_free_text_request_can_be_raised_from_the_requests_tab() -> None:
    engagement = create()["id"]
    raise_and_send(engagement, "ASK-FREE", send=False, category="root:documents")
    got = thread(engagement, "ASK-FREE").json()["ask"]
    assert got["origin"] == "requests_tab" and got["documentId"] is None and got["status"] == "draft"
    assert got["title"] == "August gap" and got["category"] == "supporting:unassigned"


# --- replies ------------------------------------------------------------------------------------

def test_reply_with_text_only_one_file_and_ten_files() -> None:
    engagement = engagement_with_request()
    text_only = reply_ok(engagement, body="  Sent the portal copy.  ")
    assert text_only["body"] == "Sent the portal copy." and text_only["files"] == []
    assert text_only["authorKind"] == "team" and text_only["authorUserId"] == str(A_MEMBER)
    assert text_only["deleted"] is False and text_only["editedAt"] is None and text_only["askId"] == "ASK-1"

    one = reply_ok(engagement, body="Portal copy attached.", files=[pdf_file()])
    assert one["files"] == [{"id": one["files"][0]["id"], "name": "modesto_gas_aug_2025.pdf",
                             "type": "application/pdf", "size": len(PDF), "pageCount": 2}]

    only_file = reply_ok(engagement, body="", files=[("scan.png", PNG, "image/png")])  # no text, a file
    assert only_file["body"] == "" and only_file["files"][0]["type"] == "image/png"
    assert only_file["files"][0]["pageCount"] == 1

    ten = reply_ok(engagement, body="All of them", files=[pdf_file(f"bill {n}.pdf") for n in range(10)])
    assert [f["name"] for f in ten["files"]] == [f"bill {n}.pdf" for n in range(10)]  # the order they were sent

    found = thread(engagement).json()
    assert [r["id"] for r in found["replies"]] == [text_only["id"], one["id"], only_file["id"], ten["id"]]
    assert found["ask"]["replyCount"] == 4 and found["ask"]["fileCount"] == 12


def test_eleven_files_are_refused_and_nothing_is_stored() -> None:
    engagement = engagement_with_request()
    response = post_reply(engagement, files=[pdf_file(f"b{n}.pdf") for n in range(11)])
    assert response.status_code == 422 and response.json() == {"detail": "too_many_files"}
    assert thread(engagement).json()["replies"] == []


def test_hostile_files_and_text() -> None:
    engagement = engagement_with_request()
    empty_file = post_reply(engagement, files=[pdf_file("empty.pdf", b"")])
    assert (empty_file.status_code, empty_file.json()) == (422, {"detail": "empty_file"})

    exe = post_reply(engagement, files=[("virus.pdf", b"MZ\x90\x00" + b"\x00" * 100, "application/pdf")])
    assert (exe.status_code, exe.json()) == (415, {"detail": "unsupported_type"})
    claims_pdf = post_reply(engagement, files=[("virus.exe", PDF, "application/pdf")])  # the name decides what it is
    assert claims_pdf.status_code == 415

    big = post_reply(engagement, files=[pdf_file("big.pdf", PDF + b"\x00" * MAX)])
    assert (big.status_code, big.json()) == (413, {"detail": "file_too_large"})

    nothing = post_reply(engagement, body="   ")
    assert (nothing.status_code, nothing.json()) == (422, {"detail": "empty_reply"})
    no_field = post_reply(engagement, body=None)
    assert (no_field.status_code, no_field.json()) == (422, {"detail": "empty_reply"})
    for bad in ("x" * 10001, "a\x00b"):
        refused = post_reply(engagement, body=bad)
        assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_body"})
    assert post_reply(engagement, body="y" * 10000).status_code == 201  # the limit itself is fine

    # a bad file among good ones: the whole reply is refused, no partial reply
    mixed = post_reply(engagement, files=[pdf_file(), ("virus.pdf", b"MZ" + b"\x00" * 50, "application/pdf")])
    assert mixed.status_code == 415
    assert len(thread(engagement).json()["replies"]) == 1
    assert post_reply(engagement, body="x", files=[pdf_file("..", PDF)]).status_code == 422  # a name of nothing


def test_unicode_and_path_traversal_names_are_made_safe() -> None:
    engagement = engagement_with_request()
    uni = reply_ok(engagement, files=[pdf_file("relevé août 水道.pdf")])
    assert uni["files"][0]["name"] == "relevé août 水道.pdf"
    down = call("GET", file_url(engagement, uni), "a_member")
    assert down.status_code == 200 and "attachment" in down.headers["content-disposition"]
    assert "filename*=utf-8''" in down.headers["content-disposition"].lower()  # RFC 5987, no raw non-ASCII header

    traversal = reply_ok(engagement, files=[pdf_file("../../../etc/passwd.pdf"), pdf_file('..\\x*y?.pdf')])
    assert [f["name"] for f in traversal["files"]] == ["passwd.pdf", "x_y_.pdf"]
    keys = asyncio.run(_admin("SELECT storage_key FROM request_reply_files WHERE reply_id = $1::uuid", traversal["id"]))
    for row in keys:
        assert "/../" not in row["storage_key"] and row["storage_key"].startswith("uploads/")
    header = call("GET", file_url(engagement, traversal, 1), "a_member").headers["content-disposition"]
    assert 'filename="x_y_.pdf"' in header and "\n" not in header and "\r" not in header


def test_the_stored_content_type_comes_from_the_bytes() -> None:
    engagement = engagement_with_request()
    refused = post_reply(engagement, files=[("looks.png", PDF, "image/png")])
    assert refused.status_code == 415
    jpeg_named_png = reply_ok(engagement, files=[("photo.png", b"\xff\xd8\xff\xe0" + b"\x00" * 20, "text/html")])
    assert jpeg_named_png["files"][0]["type"] == "image/jpeg"
    row = asyncio.run(_admin("SELECT content_type, sha256, size_bytes FROM request_reply_files"))[0]
    assert row["content_type"] == "image/jpeg" and len(row["sha256"]) == 64 and row["size_bytes"] == 24


def test_a_draft_and_an_unknown_request_take_no_replies() -> None:
    engagement = create()["id"]
    raise_and_send(engagement, "ASK-DRAFT", send=False)
    draft = post_reply(engagement, "ASK-DRAFT")
    assert (draft.status_code, draft.json()) == (409, {"detail": "request_not_sent"})
    unknown = post_reply(engagement, "NOPE")
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "request_not_found"})
    assert post_reply(engagement, "bad key/../x").status_code == 404
    assert thread(engagement, "NOPE").json() == {"detail": "request_not_found"}


def test_the_state_of_the_request_does_not_move_and_closed_requests_still_show_replies() -> None:
    engagement = engagement_with_request()
    reply_ok(engagement)
    assert thread(engagement).json()["ask"]["state"] == "requested"
    assert call("POST", f"{BASE}/{engagement}/requests/ASK-1/resolve", "a_member", {}).status_code == 200
    later = reply_ok(engagement, body="Late note")  # shown, nothing reopens
    ask = thread(engagement).json()["ask"]
    assert ask["state"] == "resolved" and ask["status"] == "closed" and ask["replyCount"] == 2
    assert later["authorKind"] == "team"


# --- status and the tree ------------------------------------------------------------------------

def tree(engagement_id: str, tab: str = "documents") -> dict[str, Any]:
    response = call("GET", f"{BASE}/{engagement_id}/requests/tree?tab={tab}", "a_member")
    assert response.status_code == 200, response.text
    return response.json()


def listed(engagement_id: str) -> dict[str, dict[str, Any]]:
    body = tree(engagement_id)
    nodes = [*body["nodes"], body["uncategorised"]]
    for node in nodes:  # walked as it grows: every node and sub-node
        nodes.extend(node["children"])
    return {r["id"]: r for node in nodes for r in node["requests"]}


def client_reply(engagement_id: str, ask_id: str, with_file: bool, seconds_from_now: int = 0) -> None:
    """A reply from a client user (BE-8 adds the role; the table already takes it), written straight to the table."""

    sql = ("INSERT INTO request_replies (org_id, engagement_id, ask_id, author_user_id, author_name, author_kind, body, "
           "created_at) SELECT org_id, id, $2, NULL, 'Dana Ortiz', 'client', 'Portal copy attached.', "
           "now() + make_interval(secs => $3) FROM engagements WHERE id = $1::uuid RETURNING id")
    reply = asyncio.run(_admin(sql, engagement_id, ask_id, float(seconds_from_now)))[0]["id"]
    if with_file:
        asyncio.run(_admin(
            "INSERT INTO request_reply_files (org_id, engagement_id, reply_id, position, file_name, content_type, "
            "size_bytes, sha256, storage_key) SELECT org_id, engagement_id, id, 1, 'modesto.pdf', 'application/pdf', "
            "10, repeat('a', 64), 'local-data/uploads/x/y' FROM request_replies WHERE id = $1", reply))


def test_status_counts_and_last_activity_in_the_tree() -> None:
    engagement = create()["id"]
    for ask_id in ("A1", "A2", "A3", "A4"):
        raise_and_send(engagement, ask_id, send=ask_id != "A4")
    assert call("POST", f"{BASE}/{engagement}/requests/A3/withdraw", "a_member", {"reason": "not needed"}).status_code == 200
    reply_ok(engagement, ask_id="A1", files=[pdf_file()])  # the team wrote last: waiting on the client
    client_reply(engagement, "A2", with_file=True, seconds_from_now=-60)  # the client wrote last, with a file

    body = tree(engagement)
    rows = listed(engagement)
    assert {i: r["status"] for i, r in rows.items()} == {
        "A1": "awaiting_client", "A2": "awaiting_review", "A3": "closed", "A4": "draft"}
    assert (rows["A1"]["replyCount"], rows["A1"]["fileCount"], rows["A1"]["lastReplyKind"]) == (1, 1, "team")
    assert (rows["A2"]["replyCount"], rows["A2"]["fileCount"], rows["A2"]["lastReplyKind"]) == (1, 1, "client")
    assert rows["A2"]["hasNewClientFile"] is True and rows["A1"]["hasNewClientFile"] is False
    assert rows["A3"]["replyCount"] == 0 and rows["A3"]["lastReplyKind"] is None
    assert rows["A1"]["lastActivityAt"] >= rows["A4"]["lastActivityAt"]  # the team reply is the latest thing on A1
    assert body["statusCounts"] == {"all": 4, "draft": 1, "awaiting_client": 1, "awaiting_review": 1, "closed": 1, "withdrawn": 0}
    assert body["tabCounts"]["documents"] == {"openCount": 3, "closedCount": 1, "statusCounts": body["statusCounts"]}
    assert body["tabCounts"]["methodology"]["statusCounts"]["all"] == 0

    # a team reply after the client's file: nothing new to look at, and the status goes back to the client
    reply_ok(engagement, ask_id="A2", body="Thanks, checking")
    rows = listed(engagement)
    assert rows["A2"]["hasNewClientFile"] is False and rows["A2"]["status"] == "awaiting_client"
    assert tree(engagement)["statusCounts"]["awaiting_client"] == 2
    # the methodology and verification tabs carry the same overall counts
    assert tree(engagement, "methodology")["tabCounts"]["documents"]["openCount"] == 3


def test_a_deleted_reply_leaves_the_counts_and_the_status() -> None:
    engagement = engagement_with_request()
    client_reply(engagement, "ASK-1", with_file=False)
    assert listed(engagement)["ASK-1"]["status"] == "awaiting_review"
    mine = reply_ok(engagement, body="On it", files=[pdf_file()])
    row = listed(engagement)["ASK-1"]
    assert (row["replyCount"], row["fileCount"], row["status"]) == (2, 1, "awaiting_client")
    assert call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{mine['id']}", "a_member").status_code == 200
    row = listed(engagement)["ASK-1"]
    assert (row["replyCount"], row["fileCount"], row["status"]) == (1, 0, "awaiting_review")


# --- tombstone ----------------------------------------------------------------------------------

def test_delete_is_a_tombstone_for_the_author_only() -> None:
    engagement = engagement_with_request()
    mine = reply_ok(engagement, body="Secret numbers", files=[pdf_file()])
    url = f"{BASE}/{engagement}/requests/ASK-1/replies/{mine['id']}"
    other = call("DELETE", url, "a_admin")  # not even an org admin
    assert (other.status_code, other.json()) == (403, {"detail": "not_author"})
    assert thread(engagement).json()["replies"][0]["deleted"] is False

    done = call("DELETE", url, "a_member")
    assert done.status_code == 200
    tomb = done.json()
    assert tomb["deleted"] is True and tomb["body"] is None and tomb["files"] == [] and tomb["deletedAt"]
    assert tomb["authorName"] == "member@acme.test" and tomb["createdAt"] == mine["createdAt"]
    listed_reply = thread(engagement).json()["replies"][0]
    assert listed_reply["id"] == mine["id"] and listed_reply["body"] is None and listed_reply["files"] == []
    assert call("DELETE", url, "a_member").status_code == 200  # again: nothing changes
    assert len(audit("request_reply_deleted")) == 1

    # the record stays; the file is no longer served
    stored = asyncio.run(_admin("SELECT body, deleted_at, deleted_by FROM request_replies WHERE id = $1::uuid",
                                mine["id"]))[0]
    assert stored["body"] == "Secret numbers" and stored["deleted_at"] is not None and stored["deleted_by"] == A_MEMBER
    assert call("GET", f"{url}/files/{mine['files'][0]['id']}/download", "a_member").json() == {"detail": "file_not_found"}
    missing = call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/not-a-uuid", "a_member")
    assert (missing.status_code, missing.json()) == (404, {"detail": "reply_not_found"})
    wrong_ask = call("DELETE", f"{BASE}/{engagement}/requests/OTHER/replies/{mine['id']}", "a_member")
    assert wrong_ask.status_code == 404


def test_a_body_over_the_cap_is_file_too_large_on_the_reply_route_only() -> None:
    engagement = engagement_with_request()
    huge = pdf_file("huge.pdf", PDF + b"\x00" * (MAX + 2 * 1024 * 1024))  # past the cap plus the multipart envelope
    response = post_reply(engagement, files=[huge])
    assert (response.status_code, response.json()) == (413, {"detail": "file_too_large"})
    assert thread(engagement).json()["replies"] == []
    # every other upload route keeps its sentence
    other = asyncio.run(_multipart("POST", f"{BASE}/{engagement}/documents/upload", "a_member", None,
                                   [huge], None))
    assert other.status_code == 413 and other.json()["detail"].startswith("File is too large.")


def stored_files(root: Any) -> list[Any]:
    return [p for p in (root / "uploads").rglob("*") if p.is_file()]


def test_bytes_are_removed_when_the_reply_is_not_written(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from backend.app.services import request_reply_service as replies

    engagement = engagement_with_request()

    async def refuse(*args: Any, **kwargs: Any) -> Any:
        raise replies.ReplyError(409, "boom")

    monkeypatch.setattr(replies, "add_reply", refuse)
    response = post_reply(engagement, files=[pdf_file(), pdf_file("two.pdf")])
    assert (response.status_code, response.json()) == (409, {"detail": "boom"})
    assert stored_files(tmp_path) == []  # both files were stored, then removed

    monkeypatch.undo()
    reply_ok(engagement, files=[pdf_file()])
    assert len(stored_files(tmp_path)) == 1  # a written reply keeps its bytes


def test_reply_files_are_marked_and_only_those_can_be_deleted_by_the_app_role() -> None:
    import asyncpg

    sql = ("INSERT INTO s1_document_files (storage_uri, org_id, file_name, size_bytes, sha256, content, kind) "
           "VALUES ($1, $2, 'a.pdf', 1, repeat('a', 64), '\\x00', $3)")
    for uri, kind in (("uploads/o/doc.pdf", "document"), ("uploads/o/reply.pdf", "request_reply")):
        asyncio.run(_admin(sql, uri, A_ORG, kind))

    async def attempt(statement: str) -> str:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(A_ORG))
            return str(await conn.execute(statement))
        finally:
            await conn.close()

    assert asyncio.run(attempt("DELETE FROM s1_document_files")) == "DELETE 1"  # the reply's file only
    left = asyncio.run(_admin("SELECT storage_uri, kind FROM s1_document_files"))
    assert [(r["storage_uri"], r["kind"]) for r in left] == [("uploads/o/doc.pdf", "document")]


def test_the_kind_of_a_stored_file_cannot_be_changed_so_a_document_file_cannot_be_deleted() -> None:
    import asyncpg

    sql = ("INSERT INTO s1_document_files (storage_uri, org_id, file_name, size_bytes, sha256, content) "
           "VALUES ('uploads/o/doc.pdf', $1, 'a.pdf', 1, repeat('a', 64), '\\x00')")
    asyncio.run(_admin(sql, A_ORG))

    async def attempt(statement: str) -> str:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(A_ORG))
            return str(await conn.execute(statement))
        finally:
            await conn.close()

    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        asyncio.run(attempt("UPDATE s1_document_files SET kind = 'request_reply'"))
    assert asyncio.run(attempt("DELETE FROM s1_document_files")) == "DELETE 0"  # still a document: not deletable
    assert len(asyncio.run(_admin("SELECT 1 FROM s1_document_files WHERE kind = 'document'"))) == 1
    # an update that leaves the kind alone is fine
    assert asyncio.run(attempt("UPDATE s1_document_files SET file_name = 'b.pdf'")) == "UPDATE 1"


def test_the_app_role_cannot_delete_or_rewrite_replies() -> None:
    engagement = engagement_with_request()
    reply_ok(engagement, files=[pdf_file()])
    import asyncpg

    async def attempt(sql: str) -> None:
        conn = await asyncpg.connect(APP_URL)
        try:
            await conn.execute("SELECT set_config('app.tenant_id', $1, false)", str(A_ORG))
            await conn.execute(sql)
        finally:
            await conn.close()

    for sql in ("DELETE FROM request_replies", "DELETE FROM request_reply_files",
                "UPDATE request_reply_files SET file_name = 'x'", "TRUNCATE request_replies"):
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            asyncio.run(attempt(sql))


# --- isolation ----------------------------------------------------------------------------------

def test_another_orgs_engagement_request_reply_and_file_are_404() -> None:
    engagement = engagement_with_request()
    mine = reply_ok(engagement, files=[pdf_file()])
    base = f"{BASE}/{engagement}/requests/ASK-1"
    for method, url in (("GET", f"{base}/thread"), ("DELETE", f"{base}/replies/{mine['id']}"),
                        ("GET", file_url(engagement, mine)), ("GET", file_url(engagement, mine, tail="preview")),
                        ("GET", file_url(engagement, mine, tail="pages/1/image"))):
        response = call(method, url, "b_member")
        assert (response.status_code, response.json()) == (404, {"detail": "engagement_not_found"}), (method, url)
    assert post_reply(engagement, token="b_member").status_code == 404

    # the other org's own engagement: my reply and file ids are not found there either
    theirs = engagement_with_request("b_member")
    for tail in ("download", "preview", "pages/1/image"):
        url = f"{BASE}/{theirs}/requests/ASK-1/replies/{mine['id']}/files/{mine['files'][0]['id']}/{tail}"
        assert call("GET", url, "b_member").json() == {"detail": "file_not_found"}
    assert call("DELETE", f"{BASE}/{theirs}/requests/ASK-1/replies/{mine['id']}", "b_member").status_code == 404
    assert thread(theirs, token="b_member").json()["replies"] == []
    assert thread(engagement, token="b_member").status_code == 404


def test_another_engagements_file_through_this_engagements_url_is_404() -> None:
    first, second = engagement_with_request(), engagement_with_request()
    reply = reply_ok(first, files=[pdf_file()])
    for tail in ("download", "preview", "pages/1/image"):
        url = f"{BASE}/{second}/requests/ASK-1/replies/{reply['id']}/files/{reply['files'][0]['id']}/{tail}"
        assert call("GET", url, "a_member").json() == {"detail": "file_not_found"}, tail
    assert call("GET", file_url(first, reply), "a_member").status_code == 200
    # a request id of another engagement is no request here
    assert call("GET", file_url(first, reply, ask_id="ASK-OTHER"), "a_member").json() == {"detail": "file_not_found"}
    # a file id from another reply of the same request does not pair with this reply
    other = reply_ok(first, files=[pdf_file("other.pdf")])
    crossed = (f"{BASE}/{first}/requests/ASK-1/replies/{reply['id']}/files/{other['files'][0]['id']}/download")
    assert call("GET", crossed, "a_member").json() == {"detail": "file_not_found"}
    assert call("GET", f"{BASE}/{first}/requests/ASK-1/replies/zzz/files/zzz/download", "a_member").status_code == 404


def test_an_org_member_who_is_not_on_the_engagement_gets_404_everywhere_until_added() -> None:
    engagement = engagement_with_request()
    mine = reply_ok(engagement, files=[pdf_file()])
    base = f"{BASE}/{engagement}/requests/ASK-1"
    gone = {"detail": "engagement_not_found"}
    for method, url in (("GET", f"{base}/thread"), ("DELETE", f"{base}/replies/{mine['id']}"),
                        ("GET", file_url(engagement, mine)), ("GET", file_url(engagement, mine, tail="preview")),
                        ("GET", file_url(engagement, mine, tail="pages/1/image"))):
        response = call(method, url, "a_member_2")
        assert (response.status_code, response.json()) == (404, gone), (method, url)
    outside = post_reply(engagement, token="a_member_2")
    assert (outside.status_code, outside.json()) == (404, gone)
    assert len(thread(engagement).json()["replies"]) == 1  # nothing was written

    add_member(engagement)
    assert call("GET", f"{base}/thread", "a_member_2").status_code == 200
    assert call("GET", file_url(engagement, mine), "a_member_2").status_code == 200
    theirs = post_reply(engagement, token="a_member_2")
    assert theirs.status_code == 201 and theirs.json()["authorUserId"] == str(A_MEMBER_2)
    assert call("DELETE", f"{base}/replies/{mine['id']}", "a_member_2").json() == {"detail": "not_author"}


def test_roles_and_an_archived_engagement() -> None:
    engagement = engagement_with_request()
    mine = reply_ok(engagement, files=[pdf_file()])
    assert call("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", "provider").status_code == 200  # support reads
    assert call("GET", file_url(engagement, mine), "provider").status_code == 200
    assert post_reply(engagement, token="provider").status_code == 403
    assert call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{mine['id']}", "provider").status_code == 403
    assert call("GET", f"{BASE}/{engagement}/requests/ASK-1/thread", None).status_code == 401
    assert post_reply(engagement, token="").status_code == 401

    assert call("PATCH", f"{BASE}/{engagement}", "a_member", {"status": "archived"}).status_code == 200
    assert thread(engagement).status_code == 200  # reading stays
    assert call("GET", file_url(engagement, mine), "a_member").status_code == 200
    archived = post_reply(engagement)
    assert (archived.status_code, archived.json()) == (409, {"detail": "engagement_archived"})
    gone = call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{mine['id']}", "a_member")
    assert (gone.status_code, gone.json()) == (409, {"detail": "engagement_archived"})
    assert post_reply(str(mine["id"])).status_code == 404  # not an engagement id at all


# --- serving ------------------------------------------------------------------------------------

def test_download_preview_and_page_images() -> None:
    engagement = engagement_with_request()
    reply = reply_ok(engagement, files=[pdf_file(), ("scan.png", PNG, "image/png"),
                                        ("books.csv", b"a,b\n1,2\n", "text/csv")])

    down = call("GET", file_url(engagement, reply), "a_member")
    assert down.status_code == 200 and down.content == PDF and down.headers["content-type"] == "application/pdf"
    assert down.headers["content-disposition"].startswith("attachment")
    assert 'filename="modesto_gas_aug_2025.pdf"' in down.headers["content-disposition"]
    assert down.headers["cache-control"] == "private, no-store" and down.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in down.headers["content-security-policy"]

    preview = call("GET", file_url(engagement, reply, tail="preview"), "a_member")
    assert preview.status_code == 200 and preview.content == PDF and preview.headers["content-disposition"].startswith("inline")
    assert preview.headers["x-frame-options"] == "SAMEORIGIN"
    assert call("GET", file_url(engagement, reply, 1, "preview"), "a_member").headers["content-type"] == "image/png"
    not_previewable = call("GET", file_url(engagement, reply, 2, "preview"), "a_member")
    assert (not_previewable.status_code, not_previewable.json()) == (415, {"detail": "preview_not_available"})
    assert call("GET", file_url(engagement, reply, 2, "download"), "a_member").content == b"a,b\n1,2\n"

    page1 = call("GET", file_url(engagement, reply, 0, "pages/1/image"), "a_member")
    page2 = call("GET", file_url(engagement, reply, 0, "pages/2/image"), "a_member")
    assert page1.status_code == page2.status_code == 200 and page1.content[:4] == b"\x89PNG" and page1.content != page2.content
    for n in ("0", "3", "999999", "abc", "-1", "1.5", "9" * 20):
        missing = call("GET", file_url(engagement, reply, 0, f"pages/{n}/image"), "a_member")
        assert (missing.status_code, missing.json()) == (404, {"detail": "page_not_found"}), n
    image = call("GET", file_url(engagement, reply, 1, "pages/1/image"), "a_member")
    assert image.status_code == 200 and image.content == PNG
    assert call("GET", file_url(engagement, reply, 1, "pages/2/image"), "a_member").status_code == 404
    assert call("GET", file_url(engagement, reply, 2, "pages/1/image"), "a_member").status_code == 404


def test_a_missing_or_foreign_stored_file_is_a_404_not_a_500(uploads: DocumentUploadService) -> None:
    engagement = engagement_with_request()
    reply = reply_ok(engagement, files=[pdf_file()])
    for key in ("local-data/uploads/someone-else/x/y/z.pdf", "../../etc/passwd", "/etc/passwd", ""):
        asyncio.run(_admin("UPDATE request_reply_files SET storage_key = $1 WHERE reply_id = $2::uuid", key, reply["id"]))
        response = call("GET", file_url(engagement, reply), "a_member")
        assert (response.status_code, response.json()) == (404, {"detail": "file_missing"}), key


# --- double submit ------------------------------------------------------------------------------

def test_the_same_idempotency_key_returns_the_same_reply() -> None:
    engagement = engagement_with_request()
    first = post_reply(engagement, files=[pdf_file()], key="form-1")
    assert first.status_code == 201
    again = post_reply(engagement, files=[pdf_file()], key="form-1")
    assert again.status_code == 200 and again.json() == first.json()
    assert post_reply(engagement, body="different text, same key", key="form-1").json() == first.json()
    assert len(thread(engagement).json()["replies"]) == 1
    assert asyncio.run(_admin("SELECT count(*) AS n FROM request_reply_files"))[0]["n"] == 1
    assert len(audit("request_reply_added")) == 1

    second = post_reply(engagement, files=[pdf_file()], key="form-2")  # another key: another reply
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"]
    assert post_reply(engagement).status_code == 201  # no key: no protection, as asked

    # the key belongs to its author: another member's identical key is their own reply
    theirs = post_reply(engagement, key="form-1", token="a_admin")
    assert theirs.status_code == 201 and theirs.json()["id"] != first.json()["id"]

    other_ask = engagement_other_ask(engagement)
    clash = post_reply(engagement, other_ask, key="form-1")
    assert (clash.status_code, clash.json()) == (409, {"detail": "idempotency_key_reused"})


def engagement_other_ask(engagement_id: str) -> str:
    raise_and_send(engagement_id, "ASK-2")
    return "ASK-2"


def test_invalid_idempotency_keys_are_refused() -> None:
    engagement = engagement_with_request()
    for bad in ("has space", "x" * 129, "semi;colon", "é"):
        try:
            response = post_reply(engagement, key=bad)
        except UnicodeEncodeError:  # a header cannot carry it at all
            continue
        assert (response.status_code, response.json()) == (422, {"detail": "invalid_idempotency_key"}), bad
    assert post_reply(engagement, key="x" * 128).status_code == 201


def test_two_submits_at_once_make_one_reply() -> None:
    engagement = engagement_with_request()
    url = f"{BASE}/{engagement}/requests/ASK-1/replies"

    async def both() -> list[Any]:
        return await asyncio.gather(*(
            _multipart("POST", url, "a_member", {"body": "Same"}, [pdf_file()], {"Idempotency-Key": "race-1"})
            for _ in range(2)))

    first, second = asyncio.run(both())
    assert sorted([first.status_code, second.status_code]) == [200, 201]
    assert first.json()["id"] == second.json()["id"]
    assert len(thread(engagement).json()["replies"]) == 1


# --- audit --------------------------------------------------------------------------------------

def test_audit_events_carry_ids_and_counts_never_text() -> None:
    engagement = engagement_with_request()
    reply = reply_ok(engagement, body="Confidential: invoice 4411 total", files=[pdf_file("secret name.pdf"), pdf_file()])
    call("GET", file_url(engagement, reply), "a_member")
    call("GET", file_url(engagement, reply, tail="preview"), "a_member")  # a preview is not a download
    call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{reply['id']}", "a_member")

    added, downloaded, deleted = audit("request_reply_added"), audit("request_file_downloaded"), audit("request_reply_deleted")
    assert len(added) == len(downloaded) == len(deleted) == 1
    assert json.loads(added[0]["metadata"]) == {"ask_id": "ASK-1", "reply_id": reply["id"], "author_kind": "team",
                                                "file_count": 2}
    assert json.loads(downloaded[0]["metadata"]) == {"ask_id": "ASK-1", "reply_id": reply["id"],
                                                     "file_id": reply["files"][0]["id"]}
    assert json.loads(deleted[0]["metadata"])["reply_id"] == reply["id"]
    assert added[0]["actor_user_id"] == A_MEMBER and added[0]["target_id"] == engagement
    everything = " ".join(r["metadata"] for r in (*added, *downloaded, *deleted))
    assert "Confidential" not in everything and "secret name" not in everything and "invoice" not in everything
    refused = post_reply(engagement, files=[("virus.pdf", b"MZ" + b"\x00" * 50, "application/pdf")])
    assert refused.status_code == 415 and len(audit("request_reply_added")) == 1  # nothing recorded for a refusal


def test_reply_delete_and_file_download_show_in_the_activity_feed() -> None:
    """DA-4: the events the routes write are in the engagement's Activity log, with their sentences."""

    engagement = engagement_with_request()
    reply = reply_ok(engagement, files=[pdf_file()])
    assert call("GET", file_url(engagement, reply), "a_member").status_code == 200
    assert call("DELETE", f"{BASE}/{engagement}/requests/ASK-1/replies/{reply['id']}", "a_member").status_code == 200
    feed = call("GET", f"{BASE}/{engagement}/activity", "a_member").json()["items"]
    by_type = {i["event_type"]: i for i in feed}
    for event in ("request_reply_added", "request_reply_deleted", "request_file_downloaded"):
        assert event in by_type, event
        assert by_type[event]["target"]["type"] == "request"
    assert by_type["request_reply_added"]["summary"].endswith("replied to the request for 'August gap'")
    assert by_type["request_reply_deleted"]["summary"].endswith("deleted a reply on the request for 'August gap'")
    assert by_type["request_file_downloaded"]["summary"].endswith("downloaded a file from the request for 'August gap'")
    assert "Portal copy attached" not in json.dumps(feed)  # never the reply's text
    assert call("GET", f"{BASE}/{engagement}/activity", "b_member").status_code == 404
